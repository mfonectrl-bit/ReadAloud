# -*- coding: utf-8 -*-
"""
core/audio_convert.py — Resample PCM thô từ Gemini TTS (mono, thường 24kHz,
xem config.TTS_SAMPLE_RATE) sang định dạng PyTgCalls cần cho raw audio input
(PCM s16le, stereo). PYTGCALLS_RATE là nguồn DUY NHẤT cho toàn project —
đổi 1 chỗ này là đủ, mọi module khác import từ đây.

Dùng ffmpeg qua subprocess — tối ưu resampler SOXR giữ dải treble sạch
và loại bỏ hiện tượng giật frame Telegram AGC. Có tích hợp đo lường perf log.
"""
import asyncio
import time
import os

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
    """Chuyển đổi PCM từ Gemini TTS sang PCM PYTGCALLS_RATE/Stereo cho PyTgCalls kèm log đo đạc thực tế."""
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

    t0 = time.perf_counter()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate(input=padded_pcm)
        elapsed = time.perf_counter() - t0

        if proc.returncode != 0:
            raise AudioConvertError(f"ffmpeg lỗi: {stderr.decode(errors='ignore')[:500]}")
        if not stdout:
            raise AudioConvertError("ffmpeg trả về audio rỗng.")
        
        # Ghi log thông số thực tế để kiểm tra hiệu năng
        log.info(f"[Perf] pcm_to_pytgcalls | in: {len(raw_pcm)}B | out: {len(stdout)}B | time: {elapsed:.3f}s")
        return stdout
    except Exception as e:
        log.error(f"Lỗi pcm_to_pytgcalls: {e}")
        raise
    
async def convert_file_to_wav48k(input_path: str, output_path: str,
                                   volume: float = 1.0, max_seconds: float = 0) -> bool:
    """Convert audio → WAV 48k stereo. max_seconds>0: cắt độ dài (giảm RAM/disk)."""
    filters = []
    if volume and volume != 1.0:
        filters.append("highpass=f=60")
        filters.append(f"volume={volume}")
        filters.append("treble=g=3:f=6000")
    else:
        filters.append("highpass=f=60")

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", input_path,
    ]
    if max_seconds and max_seconds > 0:
        cmd += ["-t", str(max_seconds)]
    cmd += [
        "-af", ",".join(filters),
        "-resampler", "soxr",
        "-precision", "28",
        "-cheby", "1",
        "-ar", str(PYTGCALLS_RATE),
        "-ac", str(PYTGCALLS_CHANNELS),
        "-f", "wav",
        output_path,
    ]

    t0 = time.perf_counter()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        elapsed = time.perf_counter() - t0

        if proc.returncode != 0:
            log.error(f"Lỗi convert file audio '{input_path}': {stderr.decode(errors='ignore')[:500]}")
            return False
        
        out_size = os.path.getsize(output_path) if os.path.exists(output_path) else 0
        log.info(f"[Perf] convert_file | file: {os.path.basename(input_path)} | size: {out_size}B | time: {elapsed:.3f}s")
        return True
    except Exception as e:
        log.error(f"Ngoại lệ convert_file_to_wav48k: {e}")
        return False


async def pcm_to_mp3(raw_pcm: bytes, sample_rate: int = PYTGCALLS_RATE,
                      channels: int = PYTGCALLS_CHANNELS, bitrate: str = "128k") -> bytes:
    """[v0.7.0] Encode PCM s16le thô (VD nhiều đoạn PCM cùng định dạng
    PYTGCALLS_RATE/stereo ghép lại, xem core/news_digest.py) sang MP3 —
    dùng cho bản tin audio tổng hợp đăng lên kênh Telegram, KHÔNG liên
    quan tới luồng phát trực tiếp qua pytgcalls (khác pcm_to_pytgcalls())."""
    if not raw_pcm or len(raw_pcm) < 100:
        raise AudioConvertError("PCM đầu vào quá ngắn hoặc rỗng.")

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "s16le", "-ar", str(sample_rate), "-ac", str(channels),
        "-i", "pipe:0",
        "-codec:a", "libmp3lame", "-b:a", bitrate,
        "-f", "mp3", "pipe:1",
    ]

    t0 = time.perf_counter()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate(input=raw_pcm)
        elapsed = time.perf_counter() - t0

        if proc.returncode != 0:
            raise AudioConvertError(f"ffmpeg lỗi encode mp3: {stderr.decode(errors='ignore')[:500]}")
        if not stdout:
            raise AudioConvertError("ffmpeg trả về mp3 rỗng.")

        log.info(f"[Perf] pcm_to_mp3 | in: {len(raw_pcm)}B | out: {len(stdout)}B | time: {elapsed:.3f}s")
        return stdout
    except Exception as e:
        log.error(f"Lỗi pcm_to_mp3: {e}")
        raise