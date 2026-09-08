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
    """Resample PCM s16le mono @ src_rate -> PCM s16le stereo @ 48kHz.
    Tuỳ chọn áp thêm tốc độ đọc (speed != 1.0) bằng atempo filter — gộp
    chung 1 lệnh ffmpeg với resample (đỡ tốn thêm 1 lần gọi subprocess
    riêng). atempo chỉ hỗ trợ 0.5–2.0 trong 1 lần áp, tự clamp về khoảng
    này nếu giá trị truyền vào vượt ngưỡng (xem config.TTS_SPEED_MIN/MAX).

    Dùng ffmpeg đọc raw PCM từ stdin, ghi raw PCM ra stdout — không tạo file
    tạm, phù hợp chạy nhiều lượt liên tiếp trên container ephemeral disk.
    """
    src_rate = src_rate or TTS_SAMPLE_RATE
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-f", "s16le", "-ar", str(src_rate), "-ac", str(src_channels),
        "-i", "pipe:0",
    ]
    if speed and abs(speed - 1.0) >= 0.02:
        speed_clamped = max(0.5, min(2.0, speed))
        cmd += ["-filter:a", f"atempo={speed_clamped:.3f}"]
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
