# -*- coding: utf-8 -*-
"""
core/audio_convert.py — Resample PCM thô từ Gemini TTS (mono, thường 24kHz,
xem config.TTS_SAMPLE_RATE) sang định dạng PyTgCalls cần cho raw audio input
(PCM s16le, 48kHz, stereo — theo tài liệu tgcalls/pytgcalls).

Dùng ffmpeg qua subprocess (đã có sẵn trên hầu hết môi trường container/
Railway) — KHÔNG dùng thư viện transcode nặng để giữ dependency tối giản.
"""
import asyncio

from config import TTS_SAMPLE_RATE
from logger import get_logger

log = get_logger("audio_convert")

PYTGCALLS_RATE     = 48000
PYTGCALLS_CHANNELS = 2
PYTGCALLS_SAMPLE_FMT = "s16le"


class AudioConvertError(Exception):
    pass

async def pcm_to_pytgcalls(raw_pcm: bytes, src_rate: int = 0, src_channels: int = 1,
                            speed: float = 1.0) -> bytes:
    src_rate = src_rate or TTS_SAMPLE_RATE
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-f", "s16le", "-ar", str(src_rate), "-ac", str(src_channels),
        "-i", "pipe:0",
    ]
    
    # Xử lý audio filter: Thêm aresample=async=1 để giữ tốc độ ổn định khi giật/mất buffer
    filters = ["aresample=async=1"]
    if speed and abs(speed - 1.0) >= 0.02:
        speed_clamped = max(0.5, min(2.0, speed))
        filters.append(f"atempo={speed_clamped:.3f}")
        
    cmd += ["-af", ",".join(filters)]
    
    cmd += [
        "-f", PYTGCALLS_SAMPLE_FMT, "-ar", str(PYTGCALLS_RATE), "-ac", str(PYTGCALLS_CHANNELS),
        "pipe:1",
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate(input=raw_pcm)
    if proc.returncode != 0:
        raise AudioConvertError(f"ffmpeg lỗi (code {proc.returncode}): {stderr.decode(errors='ignore')[:500]}")
    if not stdout:
        raise AudioConvertError("ffmpeg trả về audio rỗng — kiểm tra lại PCM đầu vào từ TTS.")
    return stdout

async def convert_file_to_wav48k(input_path: str, output_path: str, volume: float = 1.0) -> bool:
    """Chuyển đổi bất kỳ file audio nào (m4a, opus, mp3, flac...) sang WAV 48kHz Stereo 16-bit chuẩn cho PyTgCalls.

    volume: Hệ số âm lượng áp lúc convert. MẶC ĐỊNH 1.0 (KHÔNG giảm âm lượng
    ở bước này) — file cache giữ nguyên âm lượng gốc. Việc giảm âm lượng
    nhạc nền khi phát ra kênh do config.BGMUSIC_VOLUME quyết định và được áp
    Ở BƯỚC PHÁT (core/voice_manager.py::play_file), không áp ở đây, để tránh
    bug "giảm âm lượng 2 lần" (đã xảy ra trước đây khi bước convert VÀ bước
    phát cùng áp volume=0.40 → thực tế chỉ còn 16%).

    [v0.5.7] Khi volume < 1.0: THÊM `highpass=f=60` + `treble=g=4:f=8000`
    trước khi áp `volume=`. Lý do (verify bằng đo volumedetect thật — xem
    CHANGELOG [0.5.6]/[0.5.7]): pipeline ffmpeg của mình đo được là TUYẾN
    TÍNH HOÀN TOÀN, không tự làm mất treble (đã loại trừ bằng thí nghiệm đo
    năng lượng >8kHz trước/sau resample). Hiện tượng "bí" tiếng bro nghe
    được xảy ra Ở PHÍA SAU — nghi vấn AGC/noise-suppression của
    Telegram/tgcalls hiểu nhầm treble của tín hiệu đã nhỏ đi là tiếng
    hiss/noise nền rồi xén bớt (tgcalls không expose API tắt AGC/ANS — đã
    tra `AudioDescription` struct của ntgcalls, không có field nào cho
    việc này). `treble`/`highpass` ở đây là bù trước (pre-emphasis) — THỬ
    NGHIỆM, không có gì đảm bảo hết hẳn "bí", cần nghe thật qua Telegram để
    xác nhận, có thể phải chỉnh lại `g=`/`f=` sau khi bro nghe thử.
    """
    filters = ["aresample=async=1"]
    if volume and volume != 1.0:
        filters.append("highpass=f=60")
        filters.append("treble=g=4:f=8000")
        filters.append(f"volume={volume}")

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", input_path,
        "-af", ",".join(filters),
        "-ar", str(PYTGCALLS_RATE), "-ac", str(PYTGCALLS_CHANNELS),
        "-f", "wav",
        output_path
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        log.error(f"Lỗi convert file audio '{input_path}': {stderr.decode(errors='ignore')[:500]}")
        return False
    return True