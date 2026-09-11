# -*- coding: utf-8 -*-
"""
core/audio_convert.py — Resample PCM thô từ Gemini TTS (mono, thường 24kHz,
xem config.TTS_SAMPLE_RATE) sang định dạng PyTgCalls cần cho raw audio input
(PCM s16le, 24kHz, stereo — đã tối ưu giảm 50% băng thông cho kết nối Tor/VPN).

Dùng ffmpeg qua subprocess — tối ưu resampler SOXR giữ dải treble sạch
và loại bỏ hiện tượng giật frame Telegram AGC.
"""
import asyncio

from config import TTS_SAMPLE_RATE
from logger import get_logger

log = get_logger("audio_convert")

# Cấu hình đã điều chỉnh sample rate xuống 24000Hz để giảm băng thông qua Tor/VPN
PYTGCALLS_RATE     = 24000
PYTGCALLS_CHANNELS = 2
PYTGCALLS_SAMPLE_FMT = "s16le"


class AudioConvertError(Exception):
    pass

async def pcm_to_pytgcalls(raw_pcm: bytes, src_rate: int = 0, src_channels: int = 1,
                            speed: float = 1.0) -> bytes:
    """Chuyển đổi PCM từ Gemini TTS sang PCM 24kHz Stereo cho PyTgCalls."""
    if not raw_pcm or len(raw_pcm) < 100:
        raise AudioConvertError("PCM đầu vào quá ngắn hoặc rỗng.")

    src_rate = src_rate or TTS_SAMPLE_RATE

    # TẠO SILENCE PADDING: 0.05s khoảng lặng (2 byte/sample * src_channels * src_rate * 0.05)
    # Giúp triệt tiêu tiếng "pip/click" do đè buffer giữa Ping-Pong và TTS
    silence_samples = int(src_rate * src_channels * 0.05)
    silence_padding = b'\x00\x00' * silence_samples
    padded_pcm = silence_padding + raw_pcm

    filters = [
        "highpass=f=60",
        f"aresample={PYTGCALLS_RATE}:resampler=soxr:precision=28:cheby=1"
    ]
    
    if speed and abs(speed - 1.0) >= 0.02:
        speed_clamped = max(0.5, min(2.0, speed))
        filters.append(f"atempo={speed_clamped:.3f}")

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-f", "s16le", "-ar", str(src_rate), "-ac", str(src_channels),
        "-i", "pipe:0",
        "-af", ",".join(filters),
        "-f", PYTGCALLS_SAMPLE_FMT, 
        "-ac", str(PYTGCALLS_CHANNELS),
        "pipe:1",
    ]

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate(input=padded_pcm) # Truyền padded_pcm thay vì raw_pcm

        if proc.returncode != 0:
            raise AudioConvertError(f"ffmpeg lỗi: {stderr.decode(errors='ignore')[:500]}")
        if not stdout:
            raise AudioConvertError("ffmpeg trả về audio rỗng.")
        return stdout
    except Exception as e:
        log.error(f"Lỗi pcm_to_pytgcalls: {e}")
        raise
    
async def convert_file_to_wav48k(input_path: str, output_path: str, volume: float = 1.0) -> bool:
    """Chuyển đổi bất kỳ file audio nào (m4a, mp3...) sang WAV 24kHz Stereo 16-bit cho PyTgCalls.
    Tối ưu filter chain tránh clipping và chống xén tiếng do Telegram AGC/Noise Suppression.
    """
    filters = []
    
    if volume and volume != 1.0:
        # Thứ tự chuẩn: Cắt dải siêu trầm -> Giảm volume -> Bù nhẹ Treble chống đục tiếng Telegram AGC
        filters.append("highpass=f=60")
        filters.append(f"volume={volume}")
        filters.append("treble=g=3:f=6000")  # Chỉnh nhẹ g=3 ở 6kHz chuẩn hơn g=4 ở 8kHz
    else:
        filters.append("highpass=f=60")

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", input_path,
        "-af", ",".join(filters),
        "-resampler", "soxr",          # Dùng SoX resampler thay vì swresample
        "-precision", "28",
        "-cheby", "1",
        "-ar", str(PYTGCALLS_RATE), 
        "-ac", str(PYTGCALLS_CHANNELS),
        "-f", "wav",
        output_path
    ]

    try:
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
    except Exception as e:
        log.error(f"Ngoại lệ convert_file_to_wav48k: {e}")
        return False