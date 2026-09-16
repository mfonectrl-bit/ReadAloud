# -*- coding: utf-8 -*-
"""core/gemini_pool.py — Round-robin Gemini TTS pool (model + key)."""

import asyncio
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from logger import get_logger

log = get_logger("gemini_pool")

# ── TTS model config ───────────────────────────────────────────────────────

TTS_QUOTA: Dict[str, Dict[str, float]] = {
    # Live — Unlimited RPD (AI Studio free tier dashboard)
    "gemini-3.8-live":                               {"rpm": 9999, "interval": 0.0},
    "gemini-3.1-flash-live-preview":                 {"rpm": 9999, "interval": 0.0},
    "gemini-2.5-flash-native-audio-preview-12-2025": {"rpm": 9999, "interval": 0.0},
    # REST — RPD thấp, dễ 429 quota
    "gemini-3.1-flash-tts-preview":                  {"rpm": 3,    "interval": 20.0},
    "gemini-2.5-flash-preview-tts":                  {"rpm": 3,    "interval": 20.0},
}

LIVE_TTS_MODELS: set = {
    "gemini-3.8-live",
    "gemini-3.1-flash-live-preview",
    "gemini-2.5-flash-native-audio-preview-12-2025",
}

# Giới hạn Live WebSocket song song (tránh 409 / treo).
LIVE_MAX_CONCURRENT = 6
LIVE_SEMAPHORE = asyncio.Semaphore(LIVE_MAX_CONCURRENT)

LIVE_MAX_FAILS_BEFORE_SWITCH = 4
REST_MAX_FAILS_BEFORE_SWITCH = 6

# [v0.9.20] Live 3.8 đứng đầu (unlimited RPD). Không dùng
# gemini-3.8-live-extended-thinking — reasoning async, turn_complete ≠ idle,
# không hợp pure TTS đọc tin.
# Docs: ai.google.dev/gemini-api/docs/models/gemini-3.8-live
TTS_PRIORITY: List[str] = [
    "gemini-3.8-live",                               # Live 3.8 (ưu tiên)
    "gemini-3.1-flash-live-preview",                  # Live 3.1
    "gemini-2.5-flash-native-audio-preview-12-2025",  # Live 2.5
    "gemini-3.1-flash-tts-preview",                   # REST 1
    "gemini-2.5-flash-preview-tts",                   # REST 2
]


def next_model_in_chain(model: str) -> Optional[str]:
    """Trả về model kế tiếp trong TTS_PRIORITY, hoặc None nếu đã là model cuối.
    Dùng bởi tts.py khi fail liên tiếp đủ ngưỡng trên 1 model."""
    try:
        idx = TTS_PRIORITY.index(model)
    except ValueError:
        return None
    if idx + 1 < len(TTS_PRIORITY):
        return TTS_PRIORITY[idx + 1]
    return None

RETRY_AFTER_ERROR: float = 60.0   # block khi 429/quota
# [v0.9.6] Fail thường (timeout/network): chỉ block slot ngắn rồi cho thử key khác.
RETRY_AFTER_TRANSIENT: float = 2.0
PRUNE_INTERVAL: int       = 45

# [v0.9.1] Fix bug thực tế 16/09/2026: khi 1 model REST bị outage thật (mọi
# key đều timeout), pick_slot() cũ CHỈ chuyển model kế khi TOÀN BỘ key của
# model hiện tại bị block — với 76 key × SLOT_TIMEOUT=8s cần tới ~608s mới
# vét hết 1 model, trong khi GEMINI_POOL_BUDGET (core/tts.py) chỉ 65s → sweep
# không bao giờ kịp chạm model kế/Live trước khi hết ngân sách (log Railway
# 16/09: 9-10 lần thử liên tiếp, 100% cùng 1 model, chưa từng chạm REST-2
# hay Live). Thêm ngưỡng fail LIÊN TIẾP trên CÙNG 1 model (đếm dồn qua các
# key khác nhau, không phân biệt rate-limit hay lỗi khác) — chạm ngưỡng thì
# block TOÀN BỘ model đó (mọi key) trong RETRY_AFTER_ERROR giây, y hệt cách
# rate-limit đang block toàn bộ model của 1 key — để sweep rớt xuống model
# kế trong thời gian hợp lý thay vì phải vét cạn hết key. Reset về 0 mỗi khi
# model đó có 1 lần thành công. Bro chọn N=20 (thử rộng rãi qua nhiều key
# trước khi kết luận model die, không bỏ cuộc sớm như N=3).
MAX_CONSECUTIVE_FAIL_PER_MODEL: int = 20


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

        # [v0.9.0] Con trỏ round-robin key RIÊNG cho từng model (thay cho
        # _cycle_idx dùng chung 1 cycle trộn cũ) — persist giữa các lần
        # pick_slot() để trải đều tải qua các key, nhưng KHÔNG ảnh hưởng thứ
        # tự ưu tiên model (TTS_PRIORITY luôn được quét từ đầu mỗi lần gọi).
        self._key_idx: Dict[str, int] = {model: 0 for model in TTS_QUOTA}

        # [v0.9.1] Đếm số lần fail LIÊN TIẾP trên từng model (mọi key cộng
        # dồn) — xem giải thích MAX_CONSECUTIVE_FAIL_PER_MODEL ở trên.
        self._model_fail_streak: Dict[str, int] = {model: 0 for model in TTS_QUOTA}

        # [v0.9.11] Key đang được 1 request TTS giữ (Live/REST) — tránh 2
        # coroutine song song dùng chung key → 409 Conflict trên Live.
        self._busy_keys: set = set()

        log.info(f"[GeminiPool] keys={len(self._keys)} | tts_priority={TTS_PRIORITY}")

    # ── Public API ────────────────────────────────────────────────────────

    async def pick_slot(self, locked_model: Optional[str] = None) -> Optional[Tuple[str, int, str]]:
        """Trả về (model, key_index, key) rảnh tiếp theo.
        [v0.9.11] Bỏ qua key đang `_busy_keys` (đang có request khác giữ).
        Caller BẮT BUỘC `release_key(ki)` khi xong attempt (finally)."""
        if not self._keys:
            return None

        now = time.time()
        n_keys = len(self._keys)
        models = [locked_model] if locked_model else TTS_PRIORITY

        async with self._lock:
            for model in models:
                if model not in TTS_QUOTA:
                    continue
                start = self._key_idx.get(model, 0)
                for i in range(n_keys):
                    ki = (start + i) % n_keys
                    if ki in self._busy_keys:
                        continue
                    slot = self._slots.get((model, ki))
                    if slot and slot.can_use(model, now, n_keys):
                        slot.record_usage(now)
                        self._busy_keys.add(ki)
                        self._key_idx[model] = (ki + 1) % n_keys
                        return model, ki, self._keys[ki]
        return None

    async def release_key(self, ki: int) -> None:
        """[v0.9.11] Nhả key sau mỗi attempt — cho request khác được dùng."""
        async with self._lock:
            self._busy_keys.discard(ki)

    async def wait_and_pick(self, timeout: float = 5.0, locked_model: Optional[str] = None) -> Optional[Tuple[str, int, str]]:
        """Chờ tối đa `timeout` giây cho tới khi có slot rảnh.
        locked_model: nếu truyền, chỉ quét đúng model đó."""
        deadline = time.time() + timeout
        while True:
            slot = await self.pick_slot(locked_model=locked_model)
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
            # [v0.9.1] 1 lần thành công → model còn sống, reset streak fail.
            self._model_fail_streak[model] = 0

    async def record_failure(self, model: str, ki: int, is_rate_limit: bool = False, error_str: str = "") -> None:
        now = time.time()

        # [v0.9.6/v0.9.11] 429 → block dài; 409 conflict → block key mọi model
        # vài giây; timeout/lỗi thường → block ngắn 2s.
        low = (error_str or "").lower()
        is_409 = "409" in (error_str or "") or "conflict" in low
        if is_rate_limit:
            retry_seconds = RETRY_AFTER_ERROR
            if error_str:
                if "per_day" in low or "perday" in low or "requests per day" in low:
                    retry_seconds = 3600.0
                    log.warning(f"[GeminiPool] Daily quota exhausted model={model} key_idx={ki} → block 60min")
                else:
                    import re as _re
                    m = _re.search(r"retry[^\d]*(\d+(?:\.\d+)?)\s*s", error_str, _re.IGNORECASE)
                    if m:
                        retry_seconds = max(float(m.group(1)) + 5, RETRY_AFTER_ERROR)
        elif is_409:
            retry_seconds = 5.0  # key vừa conflict — nhường key khác
            log.warning(f"[GeminiPool] 409 Conflict key_idx={ki} → block key 5s (mọi model)")
        else:
            retry_seconds = RETRY_AFTER_TRANSIENT

        retry_until = now + retry_seconds
        async with self._lock:
            if is_rate_limit or is_409:
                # 429/409 tính theo KEY → block mọi model TTS của key đó.
                for _m in TTS_QUOTA:
                    s = self._slots.get((_m, ki))
                    if s:
                        s.retry_after = retry_until
            else:
                slot = self._slots.get((model, ki))
                if slot:
                    slot.retry_after = retry_until

            streak = self._model_fail_streak.get(model, 0) + 1
            self._model_fail_streak[model] = streak

    async def blacklist_model(self, model: str) -> None:
        """Vô hiệu hoá vĩnh viễn 1 model (VD: failed_precondition / region
        không hỗ trợ) trên TẤT CẢ key."""
        async with self._lock:
            for ki in range(len(self._keys)):
                s = self._slots.get((model, ki))
                if s:
                    s.retry_after = float("inf")
        log.warning(f"[GeminiPool] Model '{model}' bị blacklist (vô hiệu hoá trên mọi key)")

    async def prune(self) -> None:
        now = time.time()
        async with self._lock:
            for slot in self._slots.values():
                slot.prune_rpm(now)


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
