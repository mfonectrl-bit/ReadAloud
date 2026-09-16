# -*- coding: utf-8 -*-
"""
core/gemini_pool.py — Round-robin TTS pool cho Gemini (model + key).

Port lại đúng cơ chế GeminiPool của project "VDDubb" (managers/gemini_pool.py,
class GeminiPool) — đã chạy ổn định thật ở đó — cho use-case TTS của
ReadAloud. Khác với VDDubb 2 điểm (đã chốt với bro trước khi code):
  1. Bỏ hẳn phần Translation (TRANSLATE_QUOTA/TRANSLATE_WEIGHTS/translate
     cycle) — ReadAloud không dùng Gemini để dịch, chỉ TTS.
  2. Bỏ cơ chế `preferred_model` (lock 1 model xuyên suốt 1 "job" dub cả
     video của VDDubb) — ReadAloud mỗi chunk tin tức độc lập, không cần giữ
     giọng nhất quán xuyên nhiều đoạn dài như dub video, nên để mỗi chunk
     tự do round-robin qua weighted cycle.

Cơ chế giữ NGUYÊN như VDDubb:
  - Quota (rpm + interval) theo dõi riêng cho từng cặp (model, key) — SlotState.
  - Weighted cycle: trộn 4 model TTS theo trọng số (model live/unlimited-rpm
    ưu tiên cao hơn, model REST rate-limited ưu tiên thấp hơn) × N key, rồi
    round-robin qua cycle đó → vừa xoay model vừa xoay key, ưu tiên tự nhiên
    qua trọng số chứ không phải if/else cứng REST-rồi-Live như code cũ.
  - record_failure(): lỗi rate-limit (429/quota) → block TOÀN BỘ model của
    key đó (60 phút nếu daily quota, hoặc parse "retry in Xs" từ error);
    lỗi khác → chỉ block đúng slot (model, key) đó 60s.
"""

import asyncio
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from logger import get_logger

log = get_logger("gemini_pool")

# ── TTS model config (giữ đúng 4 model như VDDubb) ─────────────────────────

TTS_QUOTA: Dict[str, Dict[str, float]] = {
    # Unlimited RPM/RPD — không throttle interval
    "gemini-2.5-flash-native-audio-preview-12-2025": {"rpm": 9999, "interval": 0.0},
    "gemini-3.1-flash-live-preview":                 {"rpm": 9999, "interval": 0.0},
    # Rate-limited models: rpm=3, interval=20s
    "gemini-2.5-flash-preview-tts":                  {"rpm": 3,    "interval": 20.0},
    "gemini-3.1-flash-tts-preview":                  {"rpm": 3,    "interval": 20.0},
}

LIVE_TTS_MODELS: set = {
    "gemini-2.5-flash-native-audio-preview-12-2025",
    "gemini-3.1-flash-live-preview",
}

TTS_WEIGHTS: Dict[str, int] = {
    # Live models — unlimited RPD, ưu tiên trước
    "gemini-2.5-flash-native-audio-preview-12-2025": 5,
    "gemini-3.1-flash-live-preview":                 4,
    # Non-live TTS — fallback khi live fail/hết slot
    "gemini-2.5-flash-preview-tts":                  2,
    "gemini-3.1-flash-tts-preview":                  1,
}

RETRY_AFTER_ERROR: float = 60.0
CYCLE_CACHE_TTL: float    = 5.0
PRUNE_INTERVAL: int       = 45


@dataclass
class SlotState:
    rpm_log:     deque = field(default_factory=deque)
    retry_after: float = 0.0
    last_req:    float = 0.0

    def prune_rpm(self, now: float) -> None:
        cutoff = now - 60.0
        while self.rpm_log and self.rpm_log[0] < cutoff:
            self.rpm_log.popleft()

    def can_use(self, model: str, now: float, n_keys: int) -> bool:
        quota = TTS_QUOTA[model]
        if now < self.retry_after:
            return False
        interval = quota["interval"] / max(n_keys, 1)
        if interval > 0 and now - self.last_req < interval:
            return False
        self.prune_rpm(now)
        if quota["rpm"] < 9999 and len(self.rpm_log) >= quota["rpm"]:
            return False
        return True

    def record_usage(self, now: float) -> None:
        self.rpm_log.append(now)
        self.last_req = now


class GeminiPool:
    def __init__(self, keys: List[str]):
        self._keys: List[str] = list(keys)
        self._lock = asyncio.Lock()

        n_keys = max(len(self._keys), 1)
        self._slots: Dict[Tuple[str, int], SlotState] = {
            (model, ki): SlotState()
            for model in TTS_QUOTA
            for ki in range(n_keys)
        }

        self._cycle: List[Tuple[str, int]] = []
        self._cycle_expires: float = 0.0
        self._cycle_idx: int = 0

        log.info(f"[GeminiPool] keys={len(self._keys)} | tts_models={list(TTS_QUOTA.keys())}")

    # ── Public API ────────────────────────────────────────────────────────

    async def pick_slot(self) -> Optional[Tuple[str, int, str]]:
        """Trả về (model, key_index, key) rảnh tiếp theo trong weighted
        cycle, hoặc None nếu không có slot nào rảnh NGAY LÚC NÀY (không
        chờ — dùng wait_and_pick() nếu cần chờ)."""
        if not self._keys:
            return None

        now = time.time()
        n_keys = len(self._keys)

        async with self._lock:
            self._refresh_cycle(now)
            cycle = self._cycle
            if not cycle:
                return None
            n = len(cycle)
            start_idx = self._cycle_idx
            for attempt in range(n):
                idx = (start_idx + attempt) % n
                model, ki = cycle[idx]
                slot = self._slots.get((model, ki))
                if slot and slot.can_use(model, now, n_keys):
                    slot.record_usage(now)
                    self._cycle_idx = (idx + 1) % n
                    return model, ki, self._keys[ki]
        return None

    async def wait_and_pick(self, timeout: float = 5.0) -> Optional[Tuple[str, int, str]]:
        """Chờ tối đa `timeout` giây cho tới khi có slot rảnh."""
        deadline = time.time() + timeout
        while True:
            slot = await self.pick_slot()
            if slot:
                return slot
            if time.time() >= deadline:
                return None
            await asyncio.sleep(0.5)

    async def record_success(self, model: str, ki: int) -> None:
        async with self._lock:
            slot = self._slots.get((model, ki))
            if slot:
                slot.retry_after = 0.0

    async def record_failure(self, model: str, ki: int, is_rate_limit: bool = False, error_str: str = "") -> None:
        now = time.time()

        # Parse retry delay từ error message
        retry_seconds = RETRY_AFTER_ERROR  # default 60s
        if is_rate_limit and error_str:
            if "per_day" in error_str.lower() or "perday" in error_str.lower() or "requests per day" in error_str.lower():
                retry_seconds = 3600.0  # 60 phút — Gemini release quota sớm hơn RPD thực tế
                log.warning(f"[GeminiPool] Daily quota exhausted model={model} key_idx={ki} → block 60min (auto-release)")
            else:
                import re as _re
                m = _re.search(r"retry[^\d]*(\d+(?:\.\d+)?)\s*s", error_str, _re.IGNORECASE)
                if m:
                    retry_seconds = max(float(m.group(1)) + 5, RETRY_AFTER_ERROR)

        retry_until = now + retry_seconds
        async with self._lock:
            if is_rate_limit:
                # 429/quota thường tính theo KEY, không riêng model → block
                # toàn bộ model TTS của key đó.
                for _m in TTS_QUOTA:
                    s = self._slots.get((_m, ki))
                    if s:
                        s.retry_after = retry_until
            else:
                slot = self._slots.get((model, ki))
                if slot:
                    slot.retry_after = retry_until

    async def blacklist_model(self, model: str) -> None:
        """Vô hiệu hoá vĩnh viễn 1 model (VD: failed_precondition / region
        không hỗ trợ) trên TẤT CẢ key."""
        async with self._lock:
            for ki in range(len(self._keys)):
                s = self._slots.get((model, ki))
                if s:
                    s.retry_after = float("inf")
            self._cycle_expires = 0.0
        log.warning(f"[GeminiPool] Model '{model}' bị blacklist (vô hiệu hoá trên mọi key)")

    async def prune(self) -> None:
        now = time.time()
        async with self._lock:
            for slot in self._slots.values():
                slot.prune_rpm(now)

    # ── Internal cycle builder ───────────────────────────────────────────

    def _build_cycle(self) -> List[Tuple[str, int]]:
        cycle: List[Tuple[str, int]] = []
        for model, weight in TTS_WEIGHTS.items():
            if weight <= 0:
                continue
            for ki in range(len(self._keys)):
                cycle.extend([(model, ki)] * weight)
        return cycle

    def _refresh_cycle(self, now: float) -> None:
        if now > self._cycle_expires:
            self._cycle = self._build_cycle()
            self._cycle_expires = now + CYCLE_CACHE_TTL


# ── Singleton ────────────────────────────────────────────────────────────

_pool: "GeminiPool | None" = None


def get_gemini_pool(keys: Optional[List[str]] = None) -> GeminiPool:
    global _pool
    if _pool is None:
        from config import GEMINI_API_KEYS
        _pool = GeminiPool(keys if keys is not None else GEMINI_API_KEYS)
    return _pool


async def run_gemini_pool_prune(interval: int = PRUNE_INTERVAL) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await get_gemini_pool().prune()
        except Exception as e:
            log.warning(f"[GeminiPool] Lỗi prune: {e}")
