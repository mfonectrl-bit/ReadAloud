# -*- coding: utf-8 -*-
"""
core/telethon_bot.py — Điều khiển bot qua DM tới chính account userbot.

Vì sao điều khiển qua DM chứ không gõ lệnh thẳng trong channel: channel là
kênh broadcast 1 chiều, chỉ admin đăng bài được và Telegram không cho phép
"thành viên" gõ lệnh vào channel như group thường. Cách chuẩn (giống hầu hết
bot quản lý channel khác) là admin nhắn tin RIÊNG (DM) cho chính tài khoản
userbot để điều khiển, rồi userbot thao tác vào channel mục tiêu.

Lệnh hỗ trợ (gõ trong DM tới userbot):
  /attach <channel_username_hoặc_id>   — bắt đầu lắng nghe tin nhắn mới của kênh
  /detach <channel>                     — dừng & xoá kênh khỏi quản lý
  /menu   <channel>                     — mở bảng điều khiển (nút bấm)

Toàn bộ thao tác play/pause/skip/stop/mode/list đều qua NÚT trong /menu để
đỡ phải gõ lại channel mỗi lần — callback_data mang theo channel_id.

Nguồn tin: bot KHÔNG tự đi lấy dữ liệu ở đâu cả — chỉ lắng nghe
events.NewMessage() phát sinh trực tiếp trong channel/group đã /attach (bất
kể tin đó do admin tự tay đăng hay 1 hệ thống khác tự động đăng vào), lấy
text/caption của tin đó đẩy vào hàng đợi để đọc.
"""
from telethon import TelegramClient, events, utils, Button

from core.channel_manager import ChannelManager
from logger import get_logger

log = get_logger("telethon_bot")

_CB_PREFIX = "nv"   # newsvoice, để tránh đụng callback_data của app khác nếu lỡ chung bot account


def _cb(action: str, channel_id: int, extra: str = "") -> bytes:
    parts = [_CB_PREFIX, action, str(channel_id)]
    if extra:
        parts.append(extra)
    return ":".join(parts).encode()


def _parse_cb(data: bytes):
    parts = data.decode().split(":")
    if len(parts) < 3 or parts[0] != _CB_PREFIX:
        return None
    action, channel_id = parts[1], int(parts[2])
    extra = parts[3] if len(parts) > 3 else ""
    return action, channel_id, extra


async def _resolve_channel(client: TelegramClient, ref: str) -> int:
    """Chấp nhận @username, link t.me/xxx, hoặc numeric id — trả về channel_id
    "marked" chuẩn của Telethon (vd channel/supergroup luôn dạng -100xxxxxxxxxx).
    Dùng utils.get_peer_id thay vì tự tính tay để LUÔN khớp với event.chat_id
    mà Telethon trả về khi có tin nhắn mới — nếu tự tính tay dễ sai lệch
    tiền tố -100 riêng của channel/supergroup và không bao giờ khớp được."""
    entity = await client.get_entity(ref)
    return utils.get_peer_id(entity)


def _menu_buttons(channel_id: int, mode: str, playback: str):
    play_pause_btn = (
        Button.inline("⏸ Pause", _cb("pause", channel_id))
        if playback == "playing" else
        Button.inline("▶️ Play/Resume", _cb("resume", channel_id))
    )
    mode_btn = (
        Button.inline("🔀 Đổi sang: Chọn bài", _cb("setmode", channel_id, "pick"))
        if mode == "sequential" else
        Button.inline("🔀 Đổi sang: Tuần tự", _cb("setmode", channel_id, "sequential"))
    )
    return [
        [play_pause_btn, Button.inline("⏭ Skip", _cb("skip", channel_id))],
        [mode_btn],
        [Button.inline("📃 Danh sách tin chưa đọc", _cb("list", channel_id))],
        [Button.inline("ℹ️ Status", _cb("status", channel_id)), Button.inline("⏹ Stop", _cb("stop", channel_id))],
    ]


def register_handlers(client: TelegramClient, channels: ChannelManager, admin_ids: set) -> None:
    """Đăng ký toàn bộ event handler. admin_ids: set user_id được phép điều
    khiển (rỗng = cho phép chính chủ tài khoản — self-chat — điều khiển)."""

    def _is_admin(sender_id: int) -> bool:
        return not admin_ids or sender_id in admin_ids

    @client.on(events.NewMessage(pattern=r"^/attach\s+(\S+)$"))
    async def _cmd_attach(event):
        if not _is_admin(event.sender_id):
            return
        ref = event.pattern_match.group(1)
        try:
            channel_id = await _resolve_channel(client, ref)
        except Exception as e:
            await event.respond(f"⚠️ Không tìm/resolve được kênh '{ref}': {e}")
            return
        engine = channels.get_or_create(channel_id, notify_cb=lambda t: event.respond(t))
        already = await engine.state.get_attached()
        await engine.state.set_attached(True)
        if already:
            await event.respond(f"ℹ️ Kênh {channel_id} đã đang được lắng nghe rồi.")
        else:
            await event.respond(
                f"✅ Đã gắn kênh {channel_id} — bot sẽ đọc tin ngay khi có tin nhắn MỚI "
                f"xuất hiện trong kênh này (tin cũ có sẵn từ trước sẽ KHÔNG đọc lại).\n"
                f"Dùng /menu {ref} để mở bảng điều khiển."
            )

    @client.on(events.NewMessage(pattern=r"^/detach\s+(\S+)$"))
    async def _cmd_detach(event):
        if not _is_admin(event.sender_id):
            return
        ref = event.pattern_match.group(1)
        try:
            channel_id = await _resolve_channel(client, ref)
        except Exception as e:
            await event.respond(f"⚠️ Không resolve được kênh: {e}")
            return
        await channels.detach(channel_id)
        await event.respond(f"✅ Đã gỡ kênh {channel_id} khỏi quản lý (dừng đọc + rời voice chat).")

    @client.on(events.NewMessage(pattern=r"^/menu\s+(\S+)$"))
    async def _cmd_menu(event):
        if not _is_admin(event.sender_id):
            return
        ref = event.pattern_match.group(1)
        try:
            channel_id = await _resolve_channel(client, ref)
        except Exception as e:
            await event.respond(f"⚠️ Không resolve được kênh: {e}")
            return
        engine = channels.get(channel_id)
        if not engine:
            await event.respond("⚠️ Kênh này chưa được /attach — dùng /attach trước.")
            return
        mode = await engine.state.get_mode()
        playback = await engine.state.get_playback()
        await event.respond(
            f"🎙 Bảng điều khiển — kênh {channel_id}",
            buttons=_menu_buttons(channel_id, mode, playback),
        )

    @client.on(events.CallbackQuery(pattern=rf"^{_CB_PREFIX}:"))
    async def _cmd_callback(event):
        if not _is_admin(event.sender_id):
            await event.answer("Không có quyền.", alert=True)
            return
        parsed = _parse_cb(event.data)
        if not parsed:
            return
        action, channel_id, extra = parsed
        engine = channels.get(channel_id)
        if not engine:
            await event.answer("Kênh không còn được quản lý.", alert=True)
            return

        if action == "play" or action == "resume":
            msg = await engine.cmd_resume() if action == "resume" else await engine.cmd_play()
        elif action == "pause":
            msg = await engine.cmd_pause()
        elif action == "skip":
            msg = await engine.cmd_skip()
        elif action == "stop":
            msg = await engine.cmd_stop()
        elif action == "setmode":
            msg = await engine.cmd_set_mode(extra)
        elif action == "status":
            msg = await engine.cmd_status()
        elif action == "list":
            items = await engine.state.queue_peek_all(limit=10)
            if not items:
                await event.answer("Hàng đợi trống.", alert=True)
                return
            buttons = [
                [Button.inline(f"🎧 {it.get('text', '(rỗng)')[:60]}",
                                _cb("pick", channel_id, it.get("guid", "")))]
                for it in items
            ]
            await event.respond("📃 Chọn tin muốn nghe:", buttons=buttons)
            await event.answer()
            return
        elif action == "pick":
            ok = await engine.play_selected(extra)
            msg = "🎧 Đang đọc tin đã chọn." if ok else "⚠️ Không tìm thấy tin (có thể đã bị đọc/xoá)."
        else:
            msg = f"⚠️ Action không hỗ trợ: {action}"

        await event.answer()
        mode = await engine.state.get_mode()
        playback = await engine.state.get_playback()
        await event.respond(msg, buttons=_menu_buttons(channel_id, mode, playback))

    # ── Lắng nghe tin nhắn MỚI trong channel/group đã /attach ───────────
    # Handler KHÔNG dùng pattern (bắt mọi tin nhắn account nhìn thấy được),
    # tự lọc: bỏ qua chat riêng (DM lệnh điều khiển ở trên đã xử lý riêng),
    # chỉ xử lý nếu channel_id đang được quản lý (đã /attach).
    @client.on(events.NewMessage())
    async def _on_channel_message(event):
        if event.is_private:
            return
        engine = channels.get(event.chat_id)
        if not engine:
            return
        text = (event.raw_text or "").strip()
        if not text:
            # Tin không có text lẫn caption (vd chỉ có ảnh trơn, sticker,
            # tin dịch vụ ghim/pin...) — bỏ qua theo đúng yêu cầu.
            return
        try:
            await engine.handle_new_message(guid=str(event.message.id), text=text)
        except Exception as e:
            log.error(f"[{event.chat_id}] Lỗi xử lý tin nhắn mới: {e}")
