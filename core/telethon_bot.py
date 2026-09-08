# -*- coding: utf-8 -*-
"""
core/telethon_bot.py — Điều khiển bot qua DM tới 2 tài khoản khác nhau.

Vì sao điều khiển qua DM chứ không gõ lệnh thẳng trong channel: channel là
kênh broadcast 1 chiều, chỉ admin đăng bài được và Telegram không cho phép
"thành viên" gõ lệnh vào channel như group thường. Cách chuẩn (giống hầu hết
bot quản lý channel khác) là admin nhắn tin RIÊNG (DM) cho tài khoản điều
khiển, rồi userbot thao tác vào channel mục tiêu.

⚠️ VÌ SAO CẦN 2 CLIENT (user_client + bot_client), KHÔNG GỘP CHUNG 1:
Telegram chỉ cho tài khoản Bot API (đăng nhập bằng bot_token, tạo qua
@BotFather) gửi được nút (inline keyboard). Tài khoản userbot thường
(Telethon session, dùng số điện thoại) gửi nút sẽ bị SERVER Telegram âm
thầm bỏ qua — tin nhắn vẫn gửi được nhưng nút không hiện, không phải bug
code. Do đó tách:
  - user_client (userbot, số điện thoại): /attach, /detach, và lắng nghe
    tin nhắn mới trong channel/group (bot API không join được channel).
  - bot_client (Bot API, BOT_TOKEN): /menu (gửi kèm nút) + nhận callback
    khi bấm nút. Admin phải DM RIÊNG cho bot này (không phải userbot) để
    dùng /menu — và phải /start bot ít nhất 1 lần trước (yêu cầu chung của
    Bot API: bot không tự nhắn trước cho người lạ được).

Lệnh hỗ trợ:
  /attach <channel_username_hoặc_id>   — DM cho USERBOT, bắt đầu lắng nghe
  /detach <channel>                     — DM cho USERBOT, dừng & xoá kênh
  /menu   <channel>                     — DM cho BOT, mở bảng điều khiển

Toàn bộ thao tác play/pause/skip/stop/mode/list đều qua NÚT trong /menu để
đỡ phải gõ lại channel mỗi lần — callback_data mang theo channel_id. Các
thao tác này KHÔNG đụng gì tới Telegram client cụ thể nào (xem
core/news_engine.py) nên chạy đúng y hệt dù nhận callback từ bot_client.

Nguồn tin: bot KHÔNG tự đi lấy dữ liệu ở đâu cả — chỉ lắng nghe
events.NewMessage() phát sinh trực tiếp trong channel/group đã /attach (bất
kể tin đó do admin tự tay đăng hay 1 hệ thống khác tự động đăng vào), lấy
text/caption của tin đó đẩy vào hàng đợi để đọc.
"""
import asyncio

from telethon import TelegramClient, events, utils, Button
from telethon.errors import MessageNotModifiedError

from core.channel_manager import ChannelManager
from logger import get_logger

log = get_logger("telethon_bot")

# ==================== FIX LỖI PYTGCALLS TRIỆT ĐỂ ====================
from pytgcalls.mtproto.bridged_client import BridgedClient

def safe_chat_id(self, input_peer, readable=False):
    # Trường hợp 1: input_peer là số nguyên (int)
    if isinstance(input_peer, int):
        return -input_peer if readable else input_peer
        
    # Trường hợp 2: input_peer là một đối tượng Peer của Telethon (PeerChannel, PeerChat, PeerUser)
    if hasattr(input_peer, 'channel_id') and isinstance(input_peer.channel_id, int):
        return -input_peer.channel_id if readable else input_peer.channel_id
    if hasattr(input_peer, 'chat_id') and isinstance(input_peer.chat_id, int):
        return -input_peer.chat_id if readable else input_peer.chat_id
    if hasattr(input_peer, 'user_id') and isinstance(input_peer.user_id, int):
        return -input_peer.user_id if readable else input_peer.user_id

    # Trường hợp dự phòng nếu truyền vào đối tượng có sẵn thuộc tính chat_id
    try:
        return -input_peer.chat_id if readable else input_peer.chat_id
    except Exception:
        # Nếu tất cả đều thất bại, ép kiểu về chuỗi hoặc trả về chính nó để tránh crash
        return input_peer

# Ghi đè chính xác vào phương thức của Class
BridgedClient.chat_id = safe_chat_id
# =========================================================================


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


async def _resolve_channel(user_client: TelegramClient, ref: str) -> int:
    """Chấp nhận @username, link t.me/xxx, hoặc numeric id — trả về channel_id
    "marked" chuẩn của Telethon (vd channel/supergroup luôn dạng -100xxxxxxxxxx).
    Dùng utils.get_peer_id thay vì tự tính tay để LUÔN khớp với event.chat_id
    mà Telethon trả về khi có tin nhắn mới — nếu tự tính tay dễ sai lệch
    tiền tố -100 riêng của channel/supergroup và không bao giờ khớp được.

    LUÔN dùng user_client (userbot) để resolve, kể cả khi gọi từ handler của
    bot_client (/menu) — vì channel/group thường ở chế độ private, chỉ
    userbot (đã join) mới có đủ thông tin peer để resolve; bot_client
    (chưa từng join) sẽ không resolve được."""
    entity = await user_client.get_entity(ref)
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
        [Button.inline("🔄 Bật lại Phát trực tiếp", _cb("reconnect", channel_id))],
    ]


def register_handlers(user_client: TelegramClient, bot_client: TelegramClient,
                       channels: ChannelManager, admin_ids: set) -> None:
    """Đăng ký toàn bộ event handler, chia trên 2 client (xem docstring đầu
    file — lý do bắt buộc phải tách, KHÔNG gộp chung 1 client được).
    admin_ids: set user_id được phép điều khiển (rỗng = cho phép bất kỳ ai
    DM được điều khiển)."""

    def _is_admin(sender_id: int) -> bool:
        return not admin_ids or sender_id in admin_ids

    async def _panel_refresh_cb(channel_id: int) -> None:
        """Tự edit lại ĐÚNG message bảng điều khiển /menu đang mở (nếu có)
        với trạng thái/tin đang đọc MỚI NHẤT — gọi từ NewsEngine ở CẢ 2
        đường thủ công lẫn tự động (xem docstring panel_refresh_cb trong
        core/news_engine.py). Im lặng bỏ qua nếu chưa từng /menu (chưa có
        panel nào để refresh) hoặc panel đã bị xoá/không edit được nữa."""
        engine = channels.get(channel_id)
        if not engine:
            return
        panel = await engine.state.get_panel()
        if not panel:
            return
        chat_id, message_id = panel
        try:
            mode = await engine.state.get_mode()
            playback = await engine.state.get_playback()
            status = await engine.cmd_status()
            await bot_client.edit_message(chat_id, message_id, status,
                                           buttons=_menu_buttons(channel_id, mode, playback))
        except MessageNotModifiedError:
            pass
        except Exception as e:
            log.warning(f"[{channel_id}] Không tự refresh được panel: {e}")

    channels.set_panel_refresh_cb(_panel_refresh_cb)

    # ── user_client (userbot): /attach, /detach — cần userbot vì phải
    # resolve/join được channel/group, việc bot_client không làm được. ──
    @user_client.on(events.NewMessage(pattern=r"^/attach\s+(\S+)$"))
    async def _cmd_attach(event):
        if not _is_admin(event.sender_id):
            return
        ref = event.pattern_match.group(1)
        try:
            channel_id = await _resolve_channel(user_client, ref)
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
                f"Dùng /menu {ref} để mở bảng điều khiển (DM lệnh này cho BOT, "
                f"không phải cho userbot này)."
            )

    @user_client.on(events.NewMessage(pattern=r"^/detach\s+(\S+)$"))
    async def _cmd_detach(event):
        if not _is_admin(event.sender_id):
            return
        ref = event.pattern_match.group(1)
        try:
            channel_id = await _resolve_channel(user_client, ref)
        except Exception as e:
            await event.respond(f"⚠️ Không resolve được kênh: {e}")
            return
        await channels.detach(channel_id)
        await event.respond(f"✅ Đã gỡ kênh {channel_id} khỏi quản lý (dừng đọc + rời voice chat).")

    # ── bot_client (Bot API): /menu + callback nút bấm — BẮT BUỘC dùng
    # bot_client vì đây là 2 chỗ duy nhất cần gửi nút (xem docstring). ──
    @bot_client.on(events.NewMessage(pattern=r"^/menu\s+(\S+)$"))
    async def _cmd_menu(event):
        if not _is_admin(event.sender_id):
            return
        ref = event.pattern_match.group(1)
        try:
            channel_id = await _resolve_channel(user_client, ref)
        except Exception as e:
            await event.respond(f"⚠️ Không resolve được kênh: {e}")
            return
        engine = channels.get(channel_id)
        if not engine:
            await event.respond("⚠️ Kênh này chưa được /attach — DM /attach cho userbot trước.")
            return
        mode = await engine.state.get_mode()
        playback = await engine.state.get_playback()
        status = await engine.cmd_status()
        # Dùng cmd_status() (có dòng "Đang đọc: ...") NGAY từ lúc mở panel,
        # KHÔNG dùng text tĩnh "🎙 Bảng điều khiển" — nếu không, panel vừa
        # mở sẽ trắng thông tin "Đang đọc" cho tới khi track KẾ TIẾP bắt
        # đầu mới có (do _refresh_panel chỉ chạy lúc 1 track bắt đầu), dễ
        # gây hiểu lầm "tin cũ không cập nhật" dù thực ra là "chưa từng có".
        sent = await event.respond(status, buttons=_menu_buttons(channel_id, mode, playback))
        await engine.state.set_panel(event.chat_id, sent.id)

    async def _refresh_menu_after(event, engine, channel_id) -> None:
        """Cập nhật lại ĐÚNG message bảng điều khiển với trạng thái THẬT sau
        khi 1 lệnh nền (play/resume/skip/pick) chạy xong — không có bước
        này thì menu đứng mãi ở dòng tạm "Đang xử lý..."/"Đang đọc tin đã
        chọn..." không bao giờ đổi, làm admin không biết lệnh đã xong hay
        chưa (Zosh báo đúng vấn đề này qua ảnh chụp 2026-09-07)."""
        try:
            mode = await engine.state.get_mode()
            playback = await engine.state.get_playback()
            status = await engine.cmd_status()
            await event.edit(status, buttons=_menu_buttons(channel_id, mode, playback))
        except MessageNotModifiedError:
            pass
        except Exception:
            # Message có thể đã bị admin bấm nút khác đè lên/xoá trong lúc
            # lệnh nền còn chạy — bỏ qua an toàn, không phải lỗi nghiêm trọng.
            pass

    async def _run_pick_background(engine, guid: str, event, channel_id) -> None:
        try:
            await engine.play_selected(guid)
        except Exception:
            # Lỗi cụ thể đã được _speak_item log + notify_cb báo qua DM rồi
            # (xem core/news_engine.py) — ở đây chỉ cần chặn lại để asyncio
            # không báo "Task exception was never retrieved" vô ích.
            pass
        await _refresh_menu_after(event, engine, channel_id)

    async def _run_cmd_background(coro, event, engine, channel_id) -> None:
        """Chạy 1 lệnh engine CHẬM (play/resume/skip — có thể trigger TTS
        đồng bộ bên trong play_next_sequential(), xem CHANGELOG bug
        QueryIdInvalidError [0.3.10] và bản mở rộng cho play/resume/skip)
        ở background, KHÔNG await trong _cmd_callback. Lỗi cụ thể (nếu có)
        đã được _speak_item log + notify_cb báo qua DM rồi (news_engine.py)
        — ở đây chỉ chặn lại để asyncio không báo "Task exception was
        never retrieved" vô ích. Xong việc thì refresh lại menu với trạng
        thái thật (xem _refresh_menu_after)."""
        try:
            await coro
        except Exception:
            pass
        await _refresh_menu_after(event, engine, channel_id)

    @bot_client.on(events.CallbackQuery(pattern=rf"^{_CB_PREFIX}:"))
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

        if action in ("play", "resume", "skip", "reconnect"):
            # Answer + edit NGAY LẬP TỨC — KHÔNG await cmd_play()/cmd_resume()/
            # cmd_skip()/cmd_reconnect() ở đây. Cả 3 lệnh đầu có thể gọi
            # play_next_sequential() -> _speak_item() -> TTS đồng bộ (1-2
            # phút với bài dài) TRƯỚC KHI trả về, y hệt bug đã fix cho
            # action "pick" ở [0.3.10] — lần trước chỉ fix mỗi "pick", sót
            # 3 action này (log Railway thật 2026-09-07 xác nhận
            # QueryIdInvalidError lặp lại y hệt, lần này ở "play"/"resume").
            # "reconnect" tuy không TTS nhưng vẫn gọi network tới Telegram
            # (join_silent) — xếp chung cho chắc, tránh lặp lại đúng bug
            # này nếu mạng chậm bất chợt. Chạy trong background; menu hiện
            # tạm dòng "Đang xử lý...", rồi TỰ ĐỘNG cập nhật lại trạng thái
            # thật khi xong (xem _refresh_menu_after).
            if action == "skip":
                coro = engine.cmd_skip()
            elif action == "resume":
                coro = engine.cmd_resume()
            elif action == "reconnect":
                coro = engine.cmd_reconnect()
            else:
                coro = engine.cmd_play()
            asyncio.create_task(_run_cmd_background(coro, event, engine, channel_id))
            msg = {"play": "▶️ Đang xử lý...", "resume": "▶️ Đang xử lý...",
                   "skip": "⏭ Đang chuyển bài...", "reconnect": "🔄 Đang bật lại..."}[action]
            await event.answer()
            mode = await engine.state.get_mode()
            playback = await engine.state.get_playback()
            try:
                await event.edit(msg, buttons=_menu_buttons(channel_id, mode, playback))
            except MessageNotModifiedError:
                pass
            return
        elif action == "pause":
            msg = await engine.cmd_pause()
        elif action == "stop":
            msg = await engine.cmd_stop()
        elif action == "setmode":
            msg = await engine.cmd_set_mode(extra)
        elif action == "status" or action == "back":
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
            buttons.append([Button.inline("⬅️ Quay lại menu chính", _cb("back", channel_id))])
            await event.answer()
            try:
                await event.edit("📃 Chọn tin muốn nghe:", buttons=buttons)
            except MessageNotModifiedError:
                pass
            return
        elif action == "pick":
            item_exists = await engine.state.queue_peek_all(limit=1000)
            guid_found = any(it.get("guid") == extra for it in item_exists)
            if not guid_found:
                await event.answer("⚠️ Không tìm thấy tin (có thể đã bị đọc/xoá).", alert=True)
                return
            # Answer + edit NGAY LẬP TỨC — KHÔNG await play_selected() ở đây.
            # TTS + convert 1 bài có thể mất 1-2 phút (bài dài nhiều đoạn);
            # nếu chờ xong mới answer(), callback query hết hạn phía Telegram
            # (QueryIdInvalidError) → unhandled exception, menu kẹt, và về mặt
            # trải nghiệm nút bấm "đứng hình" suốt thời gian đó. Chạy
            # play_selected() ở background task, lỗi bên trong (nếu có) đã có
            # notify_cb báo riêng qua DM (xem _speak_item trong news_engine.py).
            asyncio.create_task(_run_pick_background(engine, extra, event, channel_id))
            msg = "🎧 Đang đọc tin đã chọn..."
            await event.answer()
            mode = await engine.state.get_mode()
            playback = await engine.state.get_playback()
            try:
                await event.edit(msg, buttons=_menu_buttons(channel_id, mode, playback))
            except MessageNotModifiedError:
                pass
            return
        else:
            msg = f"⚠️ Action không hỗ trợ: {action}"

        await event.answer()
        mode = await engine.state.get_mode()
        playback = await engine.state.get_playback()
        # event.edit (KHÔNG phải event.respond) để cập nhật ĐÚNG message
        # bảng điều khiển hiện có — giữ 1 menu duy nhất trong đoạn chat,
        # tránh mỗi lần bấm nút lại bắn ra 1 tin nhắn/menu mới bên dưới.
        try:
            await event.edit(msg, buttons=_menu_buttons(channel_id, mode, playback))
        except MessageNotModifiedError:
            # Nội dung + nút y hệt bản cũ (vd bấm Status 2 lần liên tiếp mà
            # trạng thái chưa đổi) — Telegram từ chối edit no-op, bỏ qua.
            pass

    # ── Lắng nghe tin nhắn MỚI trong channel/group đã /attach ───────────
    # Handler KHÔNG dùng pattern (bắt mọi tin nhắn account nhìn thấy được),
    # tự lọc: bỏ qua chat riêng (DM lệnh điều khiển ở trên đã xử lý riêng),
    # chỉ xử lý nếu channel_id đang được quản lý (đã /attach). BẮT BUỘC ở
    # user_client (userbot) vì bot_client không join channel/group nào cả,
    # sẽ không bao giờ nhận được tin nhắn từ đó.
    @user_client.on(events.NewMessage())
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
