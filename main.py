# -*- coding: utf-8 -*-
"""
main.py — Entrypoint của News Voice Bot.

Chạy độc lập: `python main.py`. Bot hoàn toàn thụ động với nguồn tin — không
tự đi lấy dữ liệu ở đâu cả, chỉ lắng nghe tin nhắn mới trong channel/group
Telegram đã /attach.
"""
import asyncio
import os
import signal
import sys

from telethon import TelegramClient
from telethon.errors import AuthKeyDuplicatedError, FloodWaitError, RpcCallFailError
from telethon.sessions import StringSession

import config
from core.background_music import BackgroundMusicLibrary
from core.channel_manager import ChannelManager
from core.telethon_bot import register_handlers
from core.tts import GeminiTTS
from core.voice_manager import VoiceManager
from logger import get_logger

log = get_logger("main")

# Delay trước connect — giảm AuthKeyDuplicated khi Railway deploy chồng
# (container cũ chưa chết hết, container mới đã connect cùng session).
# Set STARTUP_DELAY_SECONDS=0 để tắt.
STARTUP_DELAY_SECONDS = float(os.environ.get("STARTUP_DELAY_SECONDS", "8"))


def _custom_asyncio_exception_handler(loop, context):
    """Bỏ qua các log rác Cảnh báo từ asyncio do Telethon/PyTgCalls tạo ra khi ngắt kết nối."""
    msg = context.get("message", "")
    exception = context.get("exception")

    # Lọc bỏ warning 'Task was destroyed but it is pending' và 'aclose()'
    if "Task was destroyed but it is pending" in msg or "aclose()" in msg:
        return
    if isinstance(exception, RuntimeError) and "aclose()" in str(exception):
        return

    loop.default_exception_handler(context)


async def _login_with_retry(start_coro_factory, label: str) -> None:
    """Gọi start_coro_factory() (vd client.start / bot_client.start) — tự
    retry với backoff tăng dần nếu gặp lỗi TẠM THỜI phía Telegram, thay vì
    để crash toàn app.

    AuthKeyDuplicatedError: session đã bị Telegram huỷ (dùng 2 IP cùng lúc)
    → KHÔNG retry, exit ngay + hướng dẫn generate session mới.
    """
    delay = 5.0
    attempt = 0
    while True:
        attempt += 1
        try:
            await start_coro_factory()
            return
        except AuthKeyDuplicatedError:
            log.error(
                f"[Telethon] {label} AuthKeyDuplicatedError — session này đã bị "
                f"Telegram VÔ HIỆU HOÁ vĩnh viễn (dùng từ 2 IP cùng lúc, thường "
                f"do deploy chồng trên Railway). KHÔNG retry được.\n"
                f"→ Dừng HẾT instance, generate session MỚI bằng "
                f"tools/generate_session.py, set lại env, deploy 1 lần duy nhất "
                f"(replicas=1)."
            )
            raise
        except FloodWaitError as e:
            log.error(f"[Telethon] {label} dính FloodWait, chờ {e.seconds}s rồi thử lại...")
            await asyncio.sleep(e.seconds)
        except (RpcCallFailError, ValueError, ConnectionError, OSError) as e:
            log.error(
                f"[Telethon] {label} lỗi kết nối (lần {attempt}, khả năng do Telegram "
                f"đang sự cố phía server, không phải lỗi code): {e}. Thử lại sau {delay:.0f}s..."
            )
            await asyncio.sleep(delay)
            delay = min(delay * 1.5, 60.0)


def _check_config() -> bool:
    missing = []
    if not config.TELEGRAM_API_ID:
        missing.append("TELEGRAM_API_ID")
    if not config.TELEGRAM_API_HASH:
        missing.append("TELEGRAM_API_HASH")
    if not config.TELEGRAM_SESSION:
        missing.append("TELEGRAM_SESSION (tạo bằng tools/generate_session.py)")
    if not config.GEMINI_API_KEYS:
        missing.append("GEMINI_API_KEYS (hoặc GEMINI_API_KEY)")
    if not config.BOT_TOKEN:
        missing.append("BOT_TOKEN (tạo bot qua @BotFather — bắt buộc để /menu hiện được nút bấm)")
    if missing:
        log.error("Thiếu cấu hình bắt buộc: " + ", ".join(missing))
        return False
    return True


async def _disconnect_clients(*clients) -> None:
    """Disconnect sạch mọi client còn sống — gọi khi SIGTERM / shutdown."""
    for c in clients:
        if c is None:
            continue
        try:
            if c.is_connected():
                await c.disconnect()
                log.info(f"[Telethon] Đã disconnect client (id session ok).")
        except Exception as e:
            log.warning(f"[Telethon] Lỗi khi disconnect: {e}")


async def _cleanup_pending_tasks():
    """Cancel và chờ dọn dẹp toàn bộ asyncio pending tasks còn dở dang trước khi đóng loop."""
    current_task = asyncio.current_task()
    tasks = [t for t in asyncio.all_tasks() if t is not current_task and not t.done()]
    if not tasks:
        return

    log.info(f"[Shutdown] Đang dọn dẹp {len(tasks)} pending tasks...")
    for task in tasks:
        task.cancel()

    await asyncio.gather(*tasks, return_exceptions=True)


async def async_main() -> None:
    if not _check_config():
        sys.exit(1)

    loop = asyncio.get_running_loop()
    loop.set_exception_handler(_custom_asyncio_exception_handler)

    # Đợi instance cũ chết hẳn (Railway gửi SIGTERM rồi mới start container mới;
    # nếu connect quá sớm → 2 IP cùng session → AuthKeyDuplicated).
    if STARTUP_DELAY_SECONDS > 0:
        log.info(
            f"[Startup] Chờ {STARTUP_DELAY_SECONDS:.0f}s trước khi connect "
            f"(tránh AuthKeyDuplicated khi deploy chồng). "
            f"Set STARTUP_DELAY_SECONDS=0 để tắt."
        )
        await asyncio.sleep(STARTUP_DELAY_SECONDS)

    client = TelegramClient(
        StringSession(config.TELEGRAM_SESSION),
        config.TELEGRAM_API_ID,
        config.TELEGRAM_API_HASH,
    )
    bot_client = TelegramClient(
        StringSession(config.BOT_SESSION or ""),
        config.TELEGRAM_API_ID,
        config.TELEGRAM_API_HASH,
    )

    stop_event = asyncio.Event()

    def _on_signal(sig_name: str):
        log.info(f"Nhận {sig_name} — graceful shutdown (disconnect session)...")
        stop_event.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _on_signal, sig.name)
        except NotImplementedError:
            # Windows / môi trường không hỗ trợ add_signal_handler
            signal.signal(sig, lambda *a, s=sig: _on_signal(s.name))

    store = None
    voice = None
    try:
        await _login_with_retry(client.start, "Userbot")
        me = await client.get_me()
        log.info(f"[Telethon] Đăng nhập thành công: {me.first_name} (id={me.id})")

        await _login_with_retry(
            lambda: bot_client.start(bot_token=config.BOT_TOKEN), "Bot điều khiển"
        )
        bot_me = await bot_client.get_me()
        log.info(
            f"[Telethon] Bot điều khiển đăng nhập thành công: "
            f"@{bot_me.username} (id={bot_me.id})"
        )
        if not config.BOT_SESSION:
            log.info(
                "[Telethon] BOT_SESSION đang trống — set biến môi trường BOT_SESSION "
                f"bằng giá trị sau để các lần restart sau không phải login lại bot "
                f"(tránh dính FloodWait): {bot_client.session.save()}"
            )

        from core.state_store import StateStore
        store = StateStore()
        tts = GeminiTTS()
        voice = VoiceManager(client)
        await voice.start()
        music = BackgroundMusicLibrary(telethon_client=client)
        await music.load_telegram_source()

        channels = ChannelManager(store, tts, voice, music_library=music)
        register_handlers(client, bot_client, channels, config.ADMIN_USER_IDS)

        restored = await channels.restore_from_state()
        log.info(
            f"Sẵn sàng — {restored} kênh khôi phục từ lần chạy trước. "
            f"DM cho account này với /attach <channel> để bắt đầu, "
            f"rồi DM cho @{bot_me.username} với /menu <channel> để mở bảng điều khiển."
        )

        # Chạy tới khi disconnect HOẶC nhận SIGTERM/SIGINT
        run_task = asyncio.gather(
            client.run_until_disconnected(),
            bot_client.run_until_disconnected(),
        )
        stop_task = asyncio.create_task(stop_event.wait())
        done, pending = await asyncio.wait(
            {run_task, stop_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for t in pending:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
    except AuthKeyDuplicatedError:
        sys.exit(1)
    finally:
        # Quan trọng: disconnect TRƯỚC khi process chết — giải phóng session
        # phía Telegram để deploy lần sau không đụng 2 IP.
        log.info("[Shutdown] Disconnect Telethon clients & VoiceManager...")
        if voice:
            try:
                if hasattr(voice, "stop_all"):
                    await voice.stop_all()
            except Exception as e:
                log.warning(f"Lỗi dừng VoiceManager: {e}")

        await _disconnect_clients(client, bot_client)

        if store:
            try:
                await store.close()
            except Exception as e:
                log.warning(f"Lỗi đóng StateStore: {e}")

        # Cancel và dọn dẹp sạch toàn bộ tasks ngầm của Telethon/PyTgCalls
        await _cleanup_pending_tasks()
        log.info("[Shutdown] Xong.")


def main() -> None:
    try:
        asyncio.run(async_main())
    except KeyboardInterrupt:
        log.info("Đã dừng theo yêu cầu (Ctrl+C).")
    except AuthKeyDuplicatedError:
        # Đã log chi tiết trong _login_with_retry
        sys.exit(1)


if __name__ == "__main__":
    main()