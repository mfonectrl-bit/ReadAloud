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
import time
from typing import Optional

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

# [v0.6.11] Watchdog đo độ trễ event loop — CHỈ để LOG bằng chứng, không
# đụng gì tới audio/voice. Xem docstring _event_loop_lag_watchdog() bên dưới.
EVENT_LOOP_LAG_CHECK_INTERVAL_S = 1.0
EVENT_LOOP_LAG_THRESHOLD_MS = float(os.environ.get("EVENT_LOOP_LAG_THRESHOLD_MS", "300"))


async def _event_loop_lag_watchdog() -> None:
    """[v0.6.11] Watchdog cực nhẹ đo độ trễ vòng lặp asyncio — dùng để VERIFY
    (không phải fix) nghi vấn CPU host (Railway) bị giới hạn/throttle cứng
    đúng lúc xảy ra khựng-tua-nhanh (xem ROADMAP_MASTER.md, mục cgroup
    throttling từ v0.6.5 — chưa xác nhận được vì không có shell Railway).

    Cách hoạt động: lặp vô hạn, mỗi lần ngủ đúng
    EVENT_LOOP_LAG_CHECK_INTERVAL_S giây rồi đo THỜI GIAN THỰC đã trôi qua
    bằng time.monotonic(). Bản thân việc đo gần như không tốn CPU (chỉ
    sleep + trừ 2 số) — nên nếu độ lệch (lag) vượt ngưỡng
    EVENT_LOOP_LAG_THRESHOLD_MS, nghĩa là TOÀN BỘ tiến trình Python (cả
    event loop) đã bị hệ điều hành/container tạm dừng cấp CPU trong đúng
    khoảng lệch đó — không phải do audio pipeline hay logic đọc tin nặng.
    Nếu warning này xuất hiện ĐÚNG lúc bro nghe thấy khựng nhạc/tua nhanh
    → xác nhận gần như chắc chắn nguyên nhân là CPU host bị giới hạn/
    throttle, không phải lỗi trong code xử lý âm thanh.
    """
    while True:
        start = time.monotonic()
        await asyncio.sleep(EVENT_LOOP_LAG_CHECK_INTERVAL_S)
        actual = time.monotonic() - start
        lag_ms = (actual - EVENT_LOOP_LAG_CHECK_INTERVAL_S) * 1000
        if lag_ms > EVENT_LOOP_LAG_THRESHOLD_MS:
            log.warning(
                f"[EventLoopLag] Event loop bị đơ {lag_ms:.0f}ms (ngưỡng "
                f"{EVENT_LOOP_LAG_THRESHOLD_MS:.0f}ms) — nghi ngờ CPU host bị "
                f"giới hạn/throttle đúng lúc này. Nếu trùng thời điểm nghe "
                f"khựng nhạc/tua nhanh → xác nhận do CPU host, không phải "
                f"lỗi audio pipeline."
            )


# [v0.6.12] Watchdog đo CPU TỔNG của cả container — khác watchdog trên ở
# chỗ: watchdog trên chỉ thấy được nếu chính TIẾN TRÌNH PYTHON (event loop)
# bị đơ; nhưng NTgCalls mã hoá Opus chạy ở THREAD NATIVE C++ riêng, tách
# biệt khỏi event loop asyncio — event loop Python có thể vẫn chạy mượt
# (không lag) trong khi thread đó bị CPU host giành mất. Watchdog này đọc
# thẳng /proc/stat (tổng CPU toàn container, mọi tiến trình/thread) +
# cgroup cpu.stat (nr_throttled — số lần CHÍNH cgroup của container này bị
# hệ điều hành CHỦ ĐỘNG khoá CPU do vượt quota) — cả 2 đều đọc trực tiếp
# từ file, KHÔNG cần SSH/shell vào Railway.
CONTAINER_CPU_CHECK_INTERVAL_S = 2.0
CONTAINER_CPU_BUSY_THRESHOLD_PCT = float(os.environ.get("CONTAINER_CPU_BUSY_THRESHOLD_PCT", "85"))


def _read_proc_stat_cpu() -> Optional[tuple]:
    """Đọc dòng 'cpu ...' đầu tiên của /proc/stat — tổng thời gian CPU
    (cộng dồn từ lúc boot) của TOÀN container, đơn vị USER_HZ (thường
    1/100 giây), theo thứ tự: user nice system idle iowait irq softirq...
    Trả về (total, idle) hoặc None nếu không đọc được (môi trường không
    hỗ trợ /proc/stat — an toàn bỏ qua, không crash app)."""
    try:
        with open("/proc/stat") as f:
            parts = f.readline().split()
        values = [int(x) for x in parts[1:]]
        idle = values[3] + (values[4] if len(values) > 4 else 0)  # idle + iowait
        return sum(values), idle
    except Exception:
        return None


def _read_cgroup_nr_throttled() -> Optional[int]:
    """Đọc số lần cgroup CPU của container này bị hệ điều hành throttle
    (khoá CPU cứng vì vượt quota) — hỗ trợ cả cgroup v2 (/sys/fs/cgroup/
    cpu.stat) lẫn v1 (/sys/fs/cgroup/cpu/cpu.stat). Trả về None nếu không
    đọc được file nào (an toàn bỏ qua)."""
    for path in ("/sys/fs/cgroup/cpu.stat", "/sys/fs/cgroup/cpu/cpu.stat"):
        try:
            with open(path) as f:
                for line in f:
                    key, _, val = line.strip().partition(" ")
                    if key == "nr_throttled":
                        return int(val)
        except Exception:
            continue
    return None


async def _container_cpu_watchdog() -> None:
    """[v0.6.12] Xem docstring khối comment ngay phía trên. Mỗi
    CONTAINER_CPU_CHECK_INTERVAL_S giây: (1) tính % CPU bận của TOÀN
    container qua /proc/stat, log WARNING nếu vượt
    CONTAINER_CPU_BUSY_THRESHOLD_PCT; (2) so `nr_throttled` với lần đọc
    trước, log WARNING ngay nếu số này TĂNG (bất kể tăng bao nhiêu — mỗi
    lần tăng là 1 lần host THẬT SỰ khoá CPU container, không cần ngưỡng).
    """
    prev_stat = _read_proc_stat_cpu()
    prev_throttled = _read_cgroup_nr_throttled()
    if prev_stat is None and prev_throttled is None:
        log.warning(
            "[ContainerCPU] Không đọc được /proc/stat lẫn cgroup cpu.stat — "
            "môi trường không hỗ trợ, watchdog này tự tắt."
        )
        return

    while True:
        await asyncio.sleep(CONTAINER_CPU_CHECK_INTERVAL_S)

        stat = _read_proc_stat_cpu()
        if stat is not None and prev_stat is not None:
            total, idle = stat
            prev_total, prev_idle = prev_stat
            dt = total - prev_total
            if dt > 0:
                busy_pct = 100.0 * (dt - (idle - prev_idle)) / dt
                if busy_pct >= CONTAINER_CPU_BUSY_THRESHOLD_PCT:
                    log.warning(
                        f"[ContainerCPU] CPU TOÀN container đang bận "
                        f"{busy_pct:.0f}% (ngưỡng {CONTAINER_CPU_BUSY_THRESHOLD_PCT:.0f}%) "
                        f"— nếu trùng lúc nghe khựng nhạc/tua nhanh, khả năng cao "
                        f"do 1 thread nào đó (VD NTgCalls mã hoá Opus) đang chiếm "
                        f"gần hết CPU, dù event loop Python vẫn chạy bình thường."
                    )
            prev_stat = stat

        throttled = _read_cgroup_nr_throttled()
        if throttled is not None and prev_throttled is not None and throttled > prev_throttled:
            log.warning(
                f"[ContainerCPU] cgroup nr_throttled TĂNG từ {prev_throttled} lên "
                f"{throttled} — XÁC NHẬN Railway vừa THẬT SỰ khoá CPU container "
                f"này (không phải nghi ngờ, đây là số liệu cgroup thật). Nếu trùng "
                f"lúc nghe khựng nhạc/tua nhanh → chắc chắn do CPU host bị giới "
                f"hạn cứng, không phải lỗi code."
            )
        if throttled is not None:
            prev_throttled = throttled


# [v0.7.7] Watchdog RAM — bro báo OOM thật (Railway báo "Out of memory",
# xem CHANGELOG [0.7.7]), nhưng log hiện tại chỉ có hoạt động, KHÔNG có số
# liệu bộ nhớ nào để chỉ đúng thủ phạm. Watchdog này CHỈ LOG — không đổi
# hành vi/không tự action gì — để lần OOM tiếp theo có đủ căn cứ (RSS tăng
# dần theo thời điểm nào, trùng hoạt động gì) trước khi fix đúng chỗ.
MEMORY_CHECK_INTERVAL_S = 10.0
MEMORY_LOG_DELTA_MB = float(os.environ.get("MEMORY_LOG_DELTA_MB", "20"))
MEMORY_WARN_THRESHOLDS_PCT = (70, 85, 95)
# Tắt mặc định — tracemalloc có overhead CPU thật (app đã bị Railway
# throttle CPU sẵn, xem [ContainerCPU] phía trên), chỉ bật khi bro chủ
# động cần đào sâu thêm 1 đợt để bắt đúng dòng code gây leak.
MEMORY_ENABLE_TRACEMALLOC = os.environ.get("MEMORY_ENABLE_TRACEMALLOC", "0") == "1"
MEMORY_TRACE_TOP_N = int(os.environ.get("MEMORY_TRACE_TOP_N", "10"))


def _read_process_rss_bytes() -> Optional[int]:
    """Đọc VmRSS (bộ nhớ vật lý thật tiến trình Python này đang giữ) từ
    /proc/self/status — không cần thư viện ngoài (psutil)."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024  # kB -> bytes
    except Exception:
        return None
    return None


def _read_cgroup_memory_usage_bytes() -> Optional[int]:
    """Bộ nhớ TOÀN container (mọi tiến trình trong cgroup này cộng lại) —
    đây là con số Railway/kernel dùng để quyết định OOM-kill, sát hơn
    VmRSS của riêng tiến trình Python nếu có tiến trình con (ffmpeg...)."""
    for path in ("/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory/memory.usage_in_bytes"):
        try:
            with open(path) as f:
                return int(f.read().strip())
        except Exception:
            continue
    return None


def _read_cgroup_memory_limit_bytes() -> Optional[int]:
    """Giới hạn RAM cgroup được cấp (Railway set qua container spec).
    cgroup v1 khi KHÔNG giới hạn trả về 1 số cực lớn (gần 2^63) — bỏ qua
    giá trị vô nghĩa đó để không tính % sai."""
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            with open(path) as f:
                raw = f.read().strip()
            if raw == "max":
                continue
            val = int(raw)
            if 0 < val < (1 << 62):
                return val
        except Exception:
            continue
    return None


async def _container_memory_watchdog() -> None:
    """[v0.7.7] Mỗi MEMORY_CHECK_INTERVAL_S giây: log RSS tiến trình + RAM
    toàn cgroup (nếu đọc được), CHỈ khi thay đổi >= MEMORY_LOG_DELTA_MB so
    với lần log gần nhất (tránh spam log mỗi 10s suốt nhiều giờ). Khi %
    dùng so với giới hạn cgroup vượt qua các mốc MEMORY_WARN_THRESHOLDS_PCT
    lần đầu tiên (có hysteresis 10% để không cảnh báo lặp lại ngay khi dao
    động quanh mốc) → log WARNING riêng, kèm dump top allocation qua
    tracemalloc NẾU MEMORY_ENABLE_TRACEMALLOC=1 (mặc định tắt, xem hằng số
    phía trên). Không đổi bất kỳ hành vi audio/voice/redis nào."""
    if MEMORY_ENABLE_TRACEMALLOC:
        import tracemalloc
        tracemalloc.start()
        log.info("[ContainerMemory] tracemalloc đã bật (MEMORY_ENABLE_TRACEMALLOC=1) "
                 "— sẽ dump top allocation khi RAM vượt ngưỡng cảnh báo.")

    limit = _read_cgroup_memory_limit_bytes()
    if limit is None:
        log.warning("[ContainerMemory] Không đọc được giới hạn RAM cgroup — "
                    "watchdog vẫn chạy, chỉ log RSS tuyệt đối, không tính % được.")

    triggered_marks: set = set()
    last_logged_bytes = 0

    while True:
        await asyncio.sleep(MEMORY_CHECK_INTERVAL_S)

        rss = _read_process_rss_bytes()
        cgroup_usage = _read_cgroup_memory_usage_bytes()
        effective = cgroup_usage if cgroup_usage is not None else rss
        if effective is None:
            continue

        pct = (effective / limit * 100.0) if limit else None

        if abs(effective - last_logged_bytes) >= MEMORY_LOG_DELTA_MB * 1024 * 1024:
            parts = [f"RSS process={rss / 1024 / 1024:.0f}MB" if rss is not None else "RSS=?"]
            if cgroup_usage is not None:
                parts.append(f"cgroup usage={cgroup_usage / 1024 / 1024:.0f}MB")
            if pct is not None:
                parts.append(f"{pct:.0f}% giới hạn ({limit / 1024 / 1024:.0f}MB)")
            log.info("[ContainerMemory] " + ", ".join(parts))
            last_logged_bytes = effective

        if pct is not None:
            for mark in MEMORY_WARN_THRESHOLDS_PCT:
                if pct >= mark and mark not in triggered_marks:
                    triggered_marks.add(mark)
                    log.warning(
                        f"[ContainerMemory] Đã vượt {mark}% giới hạn RAM cgroup "
                        f"({effective / 1024 / 1024:.0f}MB/{limit / 1024 / 1024:.0f}MB) "
                        f"— nguy cơ OOM cao nếu tiếp tục tăng."
                    )
                    if MEMORY_ENABLE_TRACEMALLOC:
                        import tracemalloc
                        snapshot = tracemalloc.take_snapshot()
                        top = snapshot.statistics("lineno")[:MEMORY_TRACE_TOP_N]
                        lines = "\n".join(f"  #{i + 1} {stat}" for i, stat in enumerate(top))
                        log.warning(
                            f"[ContainerMemory] Top {MEMORY_TRACE_TOP_N} allocation "
                            f"tại thời điểm vượt {mark}%:\n{lines}"
                        )
                elif pct < mark - 10 and mark in triggered_marks:
                    triggered_marks.discard(mark)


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


async def _health_server(port: int) -> None:
    """[v0.9.24] HTTP server tối thiểu cho Render Web Service (free): Render
    bắt buộc service mở port, và chỉ giữ service thức nếu có request HTTP
    đi vào (ping định kỳ từ cron-job.org/UptimeRobot). Trả 200 "ok" cho
    mọi request (GET/HEAD). Chỉ dùng stdlib, không ảnh hưởng logic bot."""
    async def _handle(reader, writer):
        try:
            await asyncio.wait_for(reader.read(1024), timeout=5)
            body = b"ok"
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"
                b"Content-Length: 2\r\nConnection: close\r\n\r\n" + body
            )
            await writer.drain()
        except Exception:
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    server = await asyncio.start_server(_handle, "0.0.0.0", port)
    log.info(f"[Health] HTTP server lắng nghe cổng {port}")
    async with server:
        await server.serve_forever()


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

    # [v0.6.11] Giữ ref task này (không để bị GC giữa chừng) — được cancel
    # tự động cùng các task khác lúc shutdown qua _cleanup_pending_tasks().
    lag_watchdog_task = asyncio.create_task(_event_loop_lag_watchdog())
    # [v0.6.12] Watchdog CPU tổng container — xem docstring _container_cpu_watchdog().
    cpu_watchdog_task = asyncio.create_task(_container_cpu_watchdog())
    # [v0.7.7] Watchdog RAM — xem docstring _container_memory_watchdog().
    memory_watchdog_task = asyncio.create_task(_container_memory_watchdog())

    # [v0.9.24] Mở port NGAY (trước STARTUP_DELAY) để Render qua health check.
    # Chỉ bật khi có biến PORT (Render/Railway tự set); chạy local thì bỏ qua.
    health_task = None
    _port = os.environ.get("PORT", "").strip()
    if _port.isdigit():
        health_task = asyncio.create_task(_health_server(int(_port)))

    # Đợi instance cũ chết hẳn (Railway gửi SIGTERM rồi mới start container mới;
    # nếu connect quá sớm → 2 IP cùng session → AuthKeyDuplicated).
    if STARTUP_DELAY_SECONDS > 0:
        log.info(
            f"[Startup] Chờ {STARTUP_DELAY_SECONDS:.0f}s trước khi connect "
            f"(tránh AuthKeyDuplicated khi deploy chồng). "
            f"Set STARTUP_DELAY_SECONDS=0 để tắt."
        )
        await asyncio.sleep(STARTUP_DELAY_SECONDS)

    # [v0.6.14] connection_retries=None (vô hạn) + retry_delay=4s — mặc
    # định Telethon chỉ retry 5 lần rồi ÂM THẦM BỎ CUỘC nếu vẫn không kết
    # nối lại được (process không crash, không tự restart, nhưng mọi thao
    # tác cần mạng treo vĩnh viễn) — khớp đúng lỗi bro báo: 1 lần rớt mạng
    # kiểu "GeneratorExit ở Connection._recv_loop" là "toàn bộ đứng luôn
    # không phát gì thêm". Xác nhận với bro — xem CHANGELOG [0.6.14].
    client = TelegramClient(
        StringSession(config.TELEGRAM_SESSION),
        config.TELEGRAM_API_ID,
        config.TELEGRAM_API_HASH,
        connection_retries=None,
        retry_delay=4,
    )
    bot_client = TelegramClient(
        StringSession(config.BOT_SESSION or ""),
        config.TELEGRAM_API_ID,
        config.TELEGRAM_API_HASH,
        connection_retries=None,
        retry_delay=4,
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