# -*- coding: utf-8 -*-
"""
core/state_store.py — Lưu trạng thái từng kênh (đã attach hay chưa, hàng đợi
tin chưa đọc, mode, vị trí đang đọc) trên Redis RIÊNG của app này.

Namespace mọi key với prefix "newsvoice:" để nếu lỡ trỏ nhầm chung Redis
với app khác cũng không đụng độ key.
"""
import json
from typing import Optional

import redis.asyncio as aioredis

from config import REDIS_URL, MAX_QUEUE_SIZE
from logger import get_logger

log = get_logger("state_store")

_PREFIX = "newsvoice:"


def _k(channel_id: int, suffix: str) -> str:
    return f"{_PREFIX}{channel_id}:{suffix}"


class ChannelState:
    """1 record trạng thái cho 1 channel_id."""

    def __init__(self, redis_client: "aioredis.Redis", channel_id: int):
        self._r = redis_client
        self.channel_id = channel_id

    # --- đánh dấu kênh đã /attach (để restore sau khi restart process) ---
    async def get_attached(self) -> bool:
        return bool(await self._r.get(_k(self.channel_id, "attached")))

    async def set_attached(self, value: bool) -> None:
        key = _k(self.channel_id, "attached")
        if value:
            await self._r.set(key, "1")
        else:
            await self._r.delete(key)

    # --- mode: "sequential" | "pick" ---
    async def get_mode(self) -> str:
        val = await self._r.get(_k(self.channel_id, "mode"))
        return val.decode() if isinstance(val, bytes) else (val or "sequential")

    async def set_mode(self, mode: str) -> None:
        await self._r.set(_k(self.channel_id, "mode"), mode)

    # --- playback state: "idle" | "playing" (KHÔNG có "paused" — tắt nhạc
    # nền dùng cờ music_muted riêng, không đổi state này, xem
    # NewsEngine.cmd_pause()/cmd_resume()) ---
    async def get_playback(self) -> str:
        val = await self._r.get(_k(self.channel_id, "playback"))
        return val.decode() if isinstance(val, bytes) else (val or "idle")

    async def set_playback(self, state: str) -> None:
        await self._r.set(_k(self.channel_id, "playback"), state)

    # --- music_muted: True = nút "Pause" đã tắt nhạc nền (KHÔNG ảnh hưởng
    # gì đến việc đọc tin — xem NewsEngine.cmd_pause()/cmd_resume()). Persist
    # qua Redis (không chỉ biến bộ nhớ) để giữ đúng lựa chọn của admin/thính
    # giả kể cả khi process restart. ---
    async def get_music_muted(self) -> bool:
        return bool(await self._r.get(_k(self.channel_id, "music_muted")))

    async def set_music_muted(self, value: bool) -> None:
        key = _k(self.channel_id, "music_muted")
        if value:
            await self._r.set(key, "1")
        else:
            await self._r.delete(key)

    # --- queue: danh sách tin CHƯA đọc, FIFO cho mode sequential ---
    async def queue_len(self) -> int:
        return await self._r.llen(_k(self.channel_id, "queue"))

    async def queue_peek_all(self, limit: int = 50) -> list:
        raw_items = await self._r.lrange(_k(self.channel_id, "queue"), 0, limit - 1)
        return [json.loads(x) for x in raw_items]

    async def queue_push_new_items(self, items: list) -> int:
        """Thêm tin mới vào cuối hàng đợi, dedup theo guid (dùng Redis SET
        seen_guids). Trả về số tin THỰC SỰ mới được thêm. Nếu vượt
        MAX_QUEUE_SIZE, bỏ bớt tin CŨ NHẤT (đầu hàng đợi)."""
        added = 0
        seen_key = _k(self.channel_id, "seen_guids")
        queue_key = _k(self.channel_id, "queue")
        for item in items:
            guid = item.get("guid")
            if not guid:
                continue
            is_new = await self._r.sadd(seen_key, guid)
            if not is_new:
                continue
            await self._r.rpush(queue_key, json.dumps(item, ensure_ascii=False))
            added += 1
        # Giới hạn seen_guids không phình vô hạn qua nhiều tháng — giữ 5000
        # guid gần nhất là đủ dedup thực tế.
        await self._r.expire(seen_key, 30 * 24 * 3600)   # tự dọn nếu kênh ngừng hoạt động >30 ngày
        cur_len = await self._r.llen(queue_key)
        if cur_len > MAX_QUEUE_SIZE:
            trim_count = cur_len - MAX_QUEUE_SIZE
            await self._r.ltrim(queue_key, trim_count, -1)
            log.warning(f"[{self.channel_id}] Queue vượt {MAX_QUEUE_SIZE}, đã bỏ {trim_count} tin cũ nhất.")
        return added

    async def queue_pop_next(self) -> Optional[dict]:
        """Lấy + xoá tin ĐẦU hàng đợi (dùng cho mode sequential)."""
        raw = await self._r.lpop(_k(self.channel_id, "queue"))
        return json.loads(raw) if raw else None

    async def queue_push_front(self, item: dict) -> None:
        """Đẩy 1 tin vào ĐẦU hàng đợi (lpush) — dùng khi trả lại tin bị pop
        ra lỡ tay (vd _pop_coalesced_from_queue pop quá dư rồi muốn hoàn lại
        đúng vị trí đầu, giữ thứ tự FIFO). KHÔNG dedup theo guid ở đây vì
        tin đã từng được pop ra rồi nên guid vẫn còn trong seen_guids — nếu
        qua queue_push_new_items sẽ bị bỏ qua do trùng guid."""
        await self._r.lpush(_k(self.channel_id, "queue"), json.dumps(item, ensure_ascii=False))

    async def queue_pop_by_guid(self, guid: str) -> Optional[dict]:
        """Lấy + xoá 1 tin CỤ THỂ theo guid (dùng cho mode pick — user chọn
        tin không nhất thiết ở đầu hàng đợi)."""
        raw_items = await self._r.lrange(_k(self.channel_id, "queue"), 0, -1)
        for raw in raw_items:
            item = json.loads(raw)
            if item.get("guid") == guid:
                await self._r.lrem(_k(self.channel_id, "queue"), 1, raw)
                return item
        return None

    # --- tin đang phát hiện tại (để /status hiển thị, và resume nếu crash) ---
    async def get_now_playing(self) -> Optional[dict]:
        raw = await self._r.get(_k(self.channel_id, "now_playing"))
        return json.loads(raw) if raw else None

    async def set_now_playing(self, item: Optional[dict]) -> None:
        key = _k(self.channel_id, "now_playing")
        if item is None:
            await self._r.delete(key)
        else:
            await self._r.set(key, json.dumps(item, ensure_ascii=False))

    # --- panel: (chat_id, message_id) của bảng điều khiển /menu đang mở gần
    # nhất — để NewsEngine tự edit cập nhật khi tin đang đọc đổi (kể cả khi
    # đổi TỰ ĐỘNG, không ai bấm nút gì) ---
    async def get_panel(self) -> Optional[tuple]:
        raw = await self._r.get(_k(self.channel_id, "panel"))
        if not raw:
            return None
        try:
            chat_id_str, message_id_str = raw.split(":", 1)
            return int(chat_id_str), int(message_id_str)
        except ValueError:
            return None

    async def set_panel(self, chat_id: int, message_id: int) -> None:
        await self._r.set(_k(self.channel_id, "panel"), f"{chat_id}:{message_id}")

    # --- voice_cfg: cấu hình giọng đọc/accent/tốc độ riêng của kênh này ---
    # {
    #   "mode": "auto" | "single" | "dual",
    #   "single": {"voice": "Kore", "accent": "Northern"},
    #   "dual_a": {"voice": "Puck", "accent": "Northern"},
    #   "dual_b": {"voice": "Kore", "accent": "Southern"},
    #   "speed": 1.0
    # }
    # "auto": mỗi tin chọn NGẪU NHIÊN 1 trong 30 giọng, không áp accent.
    # "single": luôn dùng đúng 1 giọng+accent cố định.
    # "dual": mỗi tin chọn NGẪU NHIÊN giữa dual_a/dual_b (không luân phiên
    # theo thứ tự cố định — xem core/news_engine.py::_pick_voice_accent).
    _VOICE_CFG_DEFAULT = {
        "mode": "auto",
        "single": {}, "dual_a": {}, "dual_b": {},
        "speed": 1.0,
    }

    async def get_voice_config(self) -> dict:
        raw = await self._r.get(_k(self.channel_id, "voice_cfg"))
        if not raw:
            return dict(self._VOICE_CFG_DEFAULT)
        try:
            cfg = json.loads(raw)
        except ValueError:
            return dict(self._VOICE_CFG_DEFAULT)
        # Merge với default để tự vá field thiếu nếu sau này thêm field mới.
        out = dict(self._VOICE_CFG_DEFAULT)
        out.update(cfg)
        return out

    async def set_voice_config(self, cfg: dict) -> None:
        await self._r.set(_k(self.channel_id, "voice_cfg"), json.dumps(cfg, ensure_ascii=False))


class StateStore:
    def __init__(self, redis_url: str = ""):
        self._redis = aioredis.from_url(redis_url or REDIS_URL, decode_responses=True)

    def channel(self, channel_id: int) -> ChannelState:
        return ChannelState(self._redis, channel_id)

    async def list_active_channels(self) -> list:
        """Quét toàn bộ channel_id đã từng /attach (có key 'attached') — dùng
        để khôi phục danh sách kênh cần lắng nghe sau khi restart process."""
        channel_ids = set()
        async for key in self._redis.scan_iter(match=f"{_PREFIX}*:attached"):
            # key dạng "newsvoice:<channel_id>:attached"
            try:
                channel_ids.add(int(key.split(":")[1]))
            except (IndexError, ValueError):
                continue
        return list(channel_ids)

    async def close(self) -> None:
        await self._redis.aclose()
