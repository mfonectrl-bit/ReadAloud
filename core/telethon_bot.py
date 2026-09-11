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

from config import VALID_VOICES, VALID_ACCENTS, TTS_SPEED_PRESETS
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
        [Button.inline("🎙️ Giọng đọc", _cb("voicecfg", channel_id))],
        [Button.inline("ℹ️ Status", _cb("status", channel_id)), Button.inline("⏹ Stop", _cb("stop", channel_id))],
        [Button.inline("🔄 Bật lại Phát trực tiếp", _cb("reconnect", channel_id))],
    ]


# ── Menu chọn giọng/accent/tốc độ (kèm code ReadAloud, không phải phần
# _menu_buttons chính ở trên) — 3 chế độ: auto/single/dual, xem docstring
# NewsEngine._pick_voice_accent() để rõ hành vi từng chế độ khi phát tin. ──

async def _voicecfg_view(engine, channel_id: int):
    """Trả về (text, buttons) cho màn hình tổng quan cài đặt giọng đọc."""
    cfg = await engine.state.get_voice_config()
    mode = cfg.get("mode", "auto")
    lines = [f"🎙️ Cài đặt giọng đọc — kênh {channel_id}"]
    if mode == "single":
        s = cfg.get("single") or {}
        v = s.get("voice") or "(chưa chọn)"
        a = VALID_ACCENTS.get(s.get("accent", ""), "🎲 Không chọn accent")
        lines.append(f"Chế độ: 🎯 1 giọng cố định")
        lines.append(f"  Giọng: {v}  |  Accent: {a}")
    elif mode == "dual":
        a_ = cfg.get("dual_a") or {}
        b_ = cfg.get("dual_b") or {}
        lines.append("Chế độ: 🔀 2 giọng luân phiên (chọn ngẫu nhiên mỗi tin)")
        lines.append(f"  A: {a_.get('voice') or '(chưa chọn)'}  |  "
                      f"{VALID_ACCENTS.get(a_.get('accent', ''), '🎲 Không chọn accent')}")
        lines.append(f"  B: {b_.get('voice') or '(chưa chọn)'}  |  "
                      f"{VALID_ACCENTS.get(b_.get('accent', ''), '🎲 Không chọn accent')}")
    else:
        lines.append("Chế độ: 🎲 Auto — mỗi tin chọn NGẪU NHIÊN 1 trong 30 giọng, không cố định accent")
    speed = cfg.get("speed", 1.0)
    lines.append(f"Tốc độ đọc: {speed}x")
    buttons = [
        [Button.inline("🎲 Auto (ngẫu nhiên mỗi tin)", _cb("vmode_auto", channel_id))],
        [Button.inline("🎯 1 giọng cố định", _cb("vmode_single", channel_id))],
        [Button.inline("🔀 2 giọng luân phiên", _cb("vmode_dual", channel_id))],
        [Button.inline(f"⏩ Tốc độ đọc: {speed}x", _cb("vspeedmenu", channel_id))],
        [Button.inline("⬅️ Quay lại menu chính", _cb("back", channel_id))],
    ]
    return "\n".join(lines), buttons


def _voice_picker_buttons(channel_id: int, target: str, page: int = 0):
    """Danh sách 30 giọng, phân trang 10 giọng/trang (2 cột x 5 dòng).
    target: "single" | "dual_a" | "dual_b" — slot sẽ ghi giọng vào."""
    voices = list(VALID_VOICES.keys())
    page_size = 10
    total_pages = max(1, -(-len(voices) // page_size))   # ceil division
    page = max(0, min(page, total_pages - 1))
    page_voices = voices[page * page_size: page * page_size + page_size]
    rows = []
    for i in range(0, len(page_voices), 2):
        row = [
            Button.inline(f"{v} ({VALID_VOICES[v]})", _cb(f"vpick_{target}", channel_id, v))
            for v in page_voices[i:i + 2]
        ]
        rows.append(row)
    nav = []
    if page > 0:
        nav.append(Button.inline("⬅️ Trước", _cb(f"vpage_{target}", channel_id, str(page - 1))))
    if page < total_pages - 1:
        nav.append(Button.inline("Sau ➡️", _cb(f"vpage_{target}", channel_id, str(page + 1))))
    if nav:
        rows.append(nav)
    rows.append([Button.inline("⬅️ Quay lại", _cb("voicecfg", channel_id))])
    return rows


def _accent_picker_buttons(channel_id: int, target: str):
    rows = [
        [Button.inline(label, _cb(f"vaccent_{target}", channel_id, key))]
        for key, label in VALID_ACCENTS.items()
    ]
    rows.append([Button.inline("🎲 Không chọn accent (tự nhiên)", _cb(f"vaccent_{target}", channel_id, "none"))])
    rows.append([Button.inline("⬅️ Quay lại", _cb("voicecfg", channel_id))])
    return rows


def _speed_picker_buttons(channel_id: int):
    btns = [Button.inline(f"{s}x", _cb("vspeed", channel_id, str(s))) for s in TTS_SPEED_PRESETS]
    rows = [btns[i:i + 3] for i in range(0, len(btns), 3)]
    rows.append([Button.inline("⬅️ Quay lại", _cb("voicecfg", channel_id))])
    return rows


def register_handlers(user_client: TelegramClient, bot_client: TelegramClient,
                       channels: ChannelManager, admin_ids: set, bot_id: int = 0) -> None:
    """Đăng ký toàn bộ event handler, chia trên 2 client (xem docstring đầu
    file — lý do bắt buộc phải tách, KHÔNG gộp chung 1 client được).
    admin_ids: set user_id được phép điều khiển (rỗng = cho phép bất kỳ ai
    DM được điều khiển).
    bot_id: user id của chính bot_client (bot_me.id) — BẮT BUỘC để
    _on_channel_message lọc bỏ tin do chính bot vừa gửi (nút 🔊 "Bấm để
    nghe bản tin này"), tránh vòng lặp vô tận (xem CHANGELOG bug "spam nút
    🔊 vô hạn")."""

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

    async def _run_replay_background(engine, channel_id: int, guid: str) -> None:
        """Chạy play_replay() ở nền cho nút 🔊 "Nghe đọc" dưới bài gốc.
        Tự fetch lại NỘI DUNG THẬT từ tin gốc trên Telegram (get_messages
        bằng message id = guid) ngay trước khi đọc — không cache riêng,
        không giới hạn thời gian (xem docstring play_replay() trong
        core/news_engine.py). KHÔNG gọi _refresh_menu_after() như
        _run_pick_background() — nút này nằm trên 1 tin nhắn reply ĐỘC LẬP
        trong kênh đích (không phải panel /menu), edit nó thành nội dung
        status/menu là sai chỗ; giữ nguyên message + nút để còn bấm nghe
        lại nhiều lần tiếp theo."""
        try:
            text = ""
            try:
                msg = await user_client.get_messages(channel_id, ids=int(guid))
                text = (msg.raw_text or "").strip() if msg else ""
            except Exception as e:
                log.warning(f"[{channel_id}] Không fetch lại được tin gốc id={guid}: {e}")
            await engine.play_replay(guid, text)
        except Exception:
            # Lỗi cụ thể đã được _speak_item log + notify_cb báo qua DM rồi.
            pass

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

    async def _edit_safe(event, text, buttons) -> None:
        """event.edit() + nuốt MessageNotModifiedError — dùng chung cho các
        màn hình submenu giọng đọc bên dưới, tránh lặp try/except nhiều lần."""
        try:
            await event.edit(text, buttons=buttons)
        except MessageNotModifiedError:
            pass

    async def _post_listen_button(channel_id: int, guid: str, reply_to_msg_id: int) -> None:
        """Gắn nút 🔊 ngay dưới bản tin gốc trong kênh đích, để người xem
        bấm là nghe đọc lại đúng tin đó bất kỳ lúc nào — KHÔNG tạo luồng
        xử lý riêng, dùng lại đúng callback "pick" đã có sẵn ở
        /menu → 📃 Danh sách tin chưa đọc (xem _cmd_callback action=="pick").

        Giới hạn nền tảng: Telegram KHÔNG cho gắn inline button vào tin
        nhắn do người khác/kênh khác đăng — nên đây là bot_client (tài
        khoản bot riêng, vd @AI_ReadAloud_bot) REPLY 1 tin mới ngay dưới
        bài gốc, không phải sửa trực tiếp lên bài gốc.

        YÊU CẦU VẬN HÀNH: bot_client phải là member/admin có quyền đăng
        bài trong kênh/group này — nếu chưa có quyền, Telegram sẽ báo lỗi;
        bắt lại và chỉ log cảnh báo, KHÔNG được làm crash luồng nhận tin
        chính (_on_channel_message vẫn phải chạy tiếp bình thường dù gắn
        nút thất bại)."""
        try:
            await bot_client.send_message(
                channel_id,
                "🔊 Bấm để nghe bản tin này",
                reply_to=reply_to_msg_id,
                buttons=[[Button.inline("🔊 Nghe đọc", _cb("replay", channel_id, guid))]],
            )
        except Exception as e:
            log.warning(
                f"[{channel_id}] Không gắn được nút 🔊 dưới tin mới (có thể "
                f"bot_client chưa có quyền đăng bài trong kênh/group này): {e}"
            )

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
            # cmd_skip()/cmd_reconnect() ở đây. 3 lệnh đầu có thể gọi
            # play_next_sequential() -> _speak_item() -> TTS đồng bộ (1-2
            # phút với bài dài) TRƯỚC KHI trả về, y hệt bug đã fix cho
            # action "pick" ở [0.3.10]. "reconnect" tuy không TTS nhưng vẫn
            # gọi network tới Telegram (join_silent) — xếp chung cho chắc.
            # Chạy trong background; menu hiện tạm dòng "Đang xử lý...",
            # rồi TỰ ĐỘNG cập nhật lại trạng thái thật khi xong (xem
            # _refresh_menu_after).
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
        elif action == "replay":
            # Nút 🔊 "Nghe đọc" dưới bài gốc trong kênh đích — tra HISTORY
            # (7 ngày mặc định) thay vì hàng đợi, nên nghe lại được NGAY CẢ
            # KHI tin đã được đọc từ lâu (khác "pick", xem play_replay()
            # trong news_engine.py). KHÔNG edit message này (không phải
            # panel /menu) — chỉ answer() 1 toast báo đang xử lý, giữ
            # nguyên nút để bấm nghe lại nhiều lần sau này.
            asyncio.create_task(_run_replay_background(engine, channel_id, extra))
            await event.answer("🔊 Đang đọc lại tin này...")
            return
        elif action == "voicecfg":
            text, buttons = await _voicecfg_view(engine, channel_id)
            await event.answer()
            await _edit_safe(event, text, buttons)
            return
        elif action == "vmode_auto":
            cfg = await engine.state.get_voice_config()
            cfg["mode"] = "auto"
            await engine.state.set_voice_config(cfg)
            text, buttons = await _voicecfg_view(engine, channel_id)
            await event.answer("✅ Đã chuyển sang Auto (ngẫu nhiên).")
            await _edit_safe(event, text, buttons)
            return
        elif action == "vmode_single":
            await event.answer()
            await _edit_safe(event, "🎯 Chọn giọng cố định:", _voice_picker_buttons(channel_id, "single", 0))
            return
        elif action == "vmode_dual":
            await event.answer()
            await _edit_safe(event, "🔀 Chọn GIỌNG A (1 trong 2 giọng luân phiên):",
                              _voice_picker_buttons(channel_id, "dual_a", 0))
            return
        elif action.startswith("vpage_"):
            target = action[len("vpage_"):]
            page = int(extra) if extra.isdigit() else 0
            label = {"single": "🎯 Chọn giọng cố định:",
                     "dual_a": "🔀 Chọn GIỌNG A:",
                     "dual_b": "🔀 Chọn GIỌNG B:"}.get(target, "Chọn giọng:")
            await event.answer()
            await _edit_safe(event, label, _voice_picker_buttons(channel_id, target, page))
            return
        elif action.startswith("vpick_"):
            target = action[len("vpick_"):]
            voice_name = extra
            cfg = await engine.state.get_voice_config()
            slot = dict(cfg.get(target) or {})
            slot["voice"] = voice_name
            cfg[target] = slot
            await engine.state.set_voice_config(cfg)
            await event.answer(f"✅ Đã chọn giọng {voice_name}.")
            await _edit_safe(event, f"Chọn accent cho giọng {voice_name} (hoặc bỏ qua):",
                              _accent_picker_buttons(channel_id, target))
            return
        elif action.startswith("vaccent_"):
            target = action[len("vaccent_"):]
            accent_val = "" if extra == "none" else extra
            cfg = await engine.state.get_voice_config()
            slot = dict(cfg.get(target) or {})
            slot["accent"] = accent_val
            cfg[target] = slot
            if target == "dual_a":
                # Chưa xong — còn phải chọn tiếp Giọng B, CHƯA đổi mode.
                await engine.state.set_voice_config(cfg)
                await event.answer("✅ Đã lưu Giọng A — giờ chọn Giọng B.")
                await _edit_safe(event, "🔀 Chọn GIỌNG B (giọng còn lại trong cặp luân phiên):",
                                  _voice_picker_buttons(channel_id, "dual_b", 0))
                return
            # target == "single" hoặc "dual_b": bước cuối, chốt mode tương ứng.
            cfg["mode"] = "single" if target == "single" else "dual"
            await engine.state.set_voice_config(cfg)
            text, buttons = await _voicecfg_view(engine, channel_id)
            await event.answer("✅ Đã lưu cấu hình giọng đọc.")
            await _edit_safe(event, text, buttons)
            return
        elif action == "vspeedmenu":
            await event.answer()
            await _edit_safe(event, "⏩ Chọn tốc độ đọc:", _speed_picker_buttons(channel_id))
            return
        elif action == "vspeed":
            try:
                speed_val = float(extra)
            except ValueError:
                speed_val = 1.0
            cfg = await engine.state.get_voice_config()
            cfg["speed"] = speed_val
            await engine.state.set_voice_config(cfg)
            text, buttons = await _voicecfg_view(engine, channel_id)
            await event.answer(f"✅ Tốc độ đọc: {speed_val}x")
            await _edit_safe(event, text, buttons)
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
        # BẮT BUỘC: bỏ qua tin do chính bot_client gửi (vd nút 🔊 "Bấm để
        # nghe bản tin này" tự reply dưới bài gốc) — nếu không sẽ bị coi là
        # "tin mới", gắn nút tiếp, nút đó lại kích hoạt tiếp -> vòng lặp vô
        # tận (xem CHANGELOG bug "spam nút 🔊 vô hạn", báo bởi bro kèm ảnh
        # chụp màn hình).
        if bot_id and event.sender_id == bot_id:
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
            guid = str(event.message.id)
            added = await engine.handle_new_message(guid=guid, text=text)
            if added:
                # Gắn nút 🔊 ngay dưới bài gốc — chỉ khi là tin MỚI thật sự
                # (added != 0), không gắn lại cho tin trùng/bỏ qua.
                await _post_listen_button(event.chat_id, guid, event.message.id)
        except Exception as e:
            log.error(f"[{event.chat_id}] Lỗi xử lý tin nhắn mới: {e}")
