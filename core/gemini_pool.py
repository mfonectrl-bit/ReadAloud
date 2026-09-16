# -*- coding: utf-8 -*-
"""
core/gemini_pool.py — Round-robin TTS pool cho Gemini (model + key).

[v0.9.0] THAY THẾ HOÀN TOÀN cơ chế "weighted cycle" (mix cả 4 model theo
trọng số) đã port nguyên xi từ "VDDubb" ở [0.8.0] — cơ chế đó dùng ĐÚNG cho
VDDubb (Live model test trước vì cần unlimited-RPD cho dub video dài), NHƯNG
SAI với yêu cầu thật của ReadAloud (bro xác nhận trực tiếp 2026-09-16): phải
LUÔN thử 2 model TTS REST thường trước — tin cậy, nhanh — rồi mới rơi xuống
2 model Live làm fallback, KHÔNG được trộn lẫn thứ tự bằng trọng số.

Bug thực tế do thứ tự sai gây ra: `TTS_WEIGHTS` cũ liệt kê 2 model Live với
trọng số cao hơn (5, 4) đứng TRƯỚC 2 model REST (2, 1) trong dict — mà
`_build_cycle()` duyệt đúng theo thứ tự khai báo dict đó → mọi round luôn
vét cạn 2 model Live (76 key) trước, chỉ chạm tới REST sau khi Live hết key.
Khi Live bị treo/lỗi thật (đúng log Railway [0.8.1]: Live không trả về
`turn_complete`), toàn bộ time budget (SLOT_TIMEOUT × outer timeout) bị ăn
hết bởi các slot Live trước khi kịp thử slot REST nào — tin không bao giờ
được đọc.

Cơ chế MỚI — priority sweep tuần tự, KHÔNG còn trộn theo trọng số:
  TTS_PRIORITY = [REST-1, REST-2, LIVE-1, LIVE-2]  (đúng thứ tự bro yêu cầu)
  Mỗi lần `pick_slot()`: LUÔN bắt đầu quét từ REST-1 → nếu còn key rảnh của
  REST-1 (chưa bị rate-limit/lỗi block) → dùng ngay. Chỉ khi TOÀN BỘ key
  của REST-1 đều đang bị block mới rơi xuống REST-2, rồi LIVE-1, LIVE-2.
  Bên trong mỗi model, vẫn round-robin qua các key (con trỏ `_key_idx[model]`
  lưu riêng từng model, giữ nguyên giữa các lần gọi) để trải đều tải, KHÔNG
  phải lúc nào cũng bắt đầu từ key đầu tiên.

Cơ chế giữ NGUYÊN như trước (không đổi, không phải nguyên nhân bug):
  - Quota (rpm + interval) theo dõi riêng cho từng cặp (model, key) — SlotState.
  - record_failure(): lỗi rate-limit (429/quota) → block TOÀN BỘ model của
    key đó (60 phút nếu daily quota, hoặc parse "retry in Xs" từ error) —
    ĐÚNG ý bro: chỉ cần chống 429, không phải lý do để bỏ qua cả loạt key
    khác; lỗi khác (network/timeout) → chỉ block đúng slot (model, key) đó
    60s rồi được thử lại bình thường.
"""

import asyncio
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from logger import get_logger

log = get_logger("gemini_pool")

# ── TTS model config (giữ đúng 4 model) ────────────────────────────────────

TTS_QUOTA: Dict[str, Dict[str, float]] = {
    # Rate-limited models (REST, thường): rpm=3, interval=20s
    "gemini-3.1-flash-tts-preview":                  {"rpm": 3,    "interval": 20.0},    
    "gemini-2.5-flash-preview-tts":                  {"rpm": 3,    "interval": 20.0},
    # Unlimited RPM/RPD (Live) — không throttle interval
    "gemini-2.5-flash-native-audio-preview-12-2025": {"rpm": 9999, "interval": 0.0},
    "gemini-3.1-flash-live-preview":                 {"rpm": 9999, "interval": 0.0},
}

LIVE_TTS_MODELS: set = {
    "gemini-2.5-flash-native-audio-preview-12-2025",
    "gemini-3.1-flash-live-preview",
}

# [v0.9.0] Thứ tự ưu tiên CỨNG — thay hẳn TTS_WEIGHTS/weighted cycle cũ.
# Đúng yêu cầu bro: 2 model REST (thường) thử trước theo thứ tự, hết key mới
# sang model REST kế; hết cả 2 REST mới sang 2 model Live theo đúng thứ tự.
# [v0.9.1] Đổi thứ tự 2 model Live theo yêu cầu bro: Live-3.1 thử trước
# Live-2.5-native-audio (trước đây ngược lại) — không ảnh hưởng 2 model REST.
TTS_PRIORITY: List[str] = [
    "gemini-3.1-flash-live-preview",                  # Live 1
    "gemini-2.5-flash-native-audio-preview-12-2025",  # Live 2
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

RETRY_AFTER_ERROR: float = 60.0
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

        log.info(f"[GeminiPool] keys={len(self._keys)} | tts_priority={TTS_PRIORITY}")

    # ── Public API ────────────────────────────────────────────────────────

    async def pick_slot(self, locked_model: Optional[str] = None) -> Optional[Tuple[str, int, str]]:
        """Trả về (model, key_index, key) rảnh tiếp theo, LUÔN quét theo
        đúng thứ tự TTS_PRIORITY (REST trước, Live sau) — không trộn theo
        trọng số. Trong từng model, round-robin qua key theo con trỏ
        `_key_idx[model]` để trải tải. Trả None nếu KHÔNG có slot nào rảnh
        NGAY LÚC NÀY ở bất kỳ model nào (không chờ — dùng wait_and_pick() nếu
        cần chờ).

        locked_model: nếu truyền, chỉ quét đúng model đó (dùng khi tts.py
        đã chuyển sang model kế và muốn giữ model đó)."""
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
                    slot = self._slots.get((model, ki))
                    if slot and slot.can_use(model, now, n_keys):
                        slot.record_usage(now)
                        self._key_idx[model] = (ki + 1) % n_keys
                        return model, ki, self._keys[ki]
        return None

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

            # [v0.9.1] Đếm dồn fail liên tiếp trên model này (bất kể
            # rate-limit hay lỗi khác, bất kể key nào) — chạm ngưỡng thì
            # block toàn bộ model (mọi key) để sweep rớt xuống model kế
            # thay vì phải vét cạn hàng chục/hàng trăm key.
            streak = self._model_fail_streak.get(model, 0) + 1
            self._model_fail_streak[model] = streak
            if streak >= MAX_CONSECUTIVE_FAIL_PER_MODEL:
                for ki2 in range(len(self._keys)):
                    s = self._slots.get((model, ki2))
                    if s:
                        s.retry_after = max(s.retry_after, retry_until)
                self._model_fail_streak[model] = 0
                log.warning(
                    f"[GeminiPool] model={model} fail {streak} lần liên tiếp "
                    f"→ block TOÀN BỘ model {RETRY_AFTER_ERROR:.0f}s, sweep "
                    f"chuyển sang model kế."
                )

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
