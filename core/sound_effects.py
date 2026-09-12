# -*- coding: utf-8 -*-
"""
core/sound_effects.py — Sinh các đoạn âm thanh ngắn (hiệu ứng chuyển tiếp)
TRỰC TIẾP bằng sóng sine, KHÔNG dùng file audio bên ngoài.

Sinh thẳng ở đúng sample rate/channels PyTgCalls cần nên dùng ngay với
VoiceManager.play_pcm(), KHÔNG cần qua bước resample của core/audio_convert.py.

[Fix đồng bộ rate] PYTGCALLS_RATE/PYTGCALLS_CHANNELS import THẲNG từ
core/audio_convert.py — đây là nguồn duy nhất cho toàn bộ project, không
tự khai báo hằng số riêng ở đây nữa. Trước đây file này tự set cứng 48000
trong khi audio_convert.py + voice_manager.py dùng 24000 → PCM sinh ra ở
48kHz nhưng play_pcm() lại ghi header WAV theo 24kHz (đọc PYTGCALLS_RATE
từ audio_convert.py) → phát sai tốc độ/tông. Giờ đổi giá trị chỉ cần sửa
1 chỗ duy nhất: audio_convert.PYTGCALLS_RATE.
"""
import array
import math

from core.audio_convert import PYTGCALLS_RATE, PYTGCALLS_CHANNELS


def _tone_samples(freq: float, duration_s: float, sample_rate: int,
                  amplitude: float = 0.45, fade_s: float = 0.012) -> list:
    """1 tiếng sine đơn, có fade in/out triệt tiêu hoàn toàn pop/click."""
    n = int(sample_rate * duration_s)
    fade = max(1, int(sample_rate * fade_s))
    samples = []
    for i in range(n):
        env = 1.0
        if i < fade:
            env = i / fade
        elif i > n - fade:
            env = (n - i) / fade
        # Thêm harmonic nhẹ (octave) cho âm thanh dày và ấm
        fundamental = math.sin(2 * math.pi * freq * i / sample_rate)
        harmonic = 0.25 * math.sin(2 * math.pi * freq * 2 * i / sample_rate)
        val = amplitude * env * (fundamental + harmonic)
        samples.append(int(max(-1.0, min(1.0, val)) * 32767))
    return samples


def _silence(duration_s: float, sample_rate: int) -> list:
    """Sinh khoảng lặng (silence)."""
    return [0] * int(sample_rate * duration_s)


def _to_stereo_pcm(mono: list, channels: int) -> bytes:
    """Chuyển mảng sample Mono thành chuỗi Bytes Stereo s16le."""
    buf = array.array("h")
    for s in mono:
        for _ in range(channels):
            buf.append(s)
    return buf.tobytes()


def generate_news_stinger_pcm(sample_rate: int = PYTGCALLS_RATE,
                               channels: int = PYTGCALLS_CHANNELS) -> bytes:
    """PCM s16le — 3 nốt ping pong mượt mà (C5 -> E5 -> G5).
    Đã tăng khoảng lặng tail lên 0.15s để làm dịu chuyển tiếp stream.
    """
    head = _silence(0.03, sample_rate)
    
    n1 = _tone_samples(523.25, 0.09, sample_rate, amplitude=0.40, fade_s=0.015)  # Nốt C5
    gap1 = _silence(0.04, sample_rate)
    n2 = _tone_samples(659.25, 0.09, sample_rate, amplitude=0.42, fade_s=0.015)  # Nốt E5
    gap2 = _silence(0.04, sample_rate)
    n3 = _tone_samples(783.99, 0.18, sample_rate, amplitude=0.45, fade_s=0.025)  # Nốt G5 (fade nhẹ hơn)
    
    # Tăng tail từ 0.05s lên 0.15s để triệt tiêu tiếng "pip" do hẫng buffer trước khi đọc tin
    tail = _silence(0.15, sample_rate)

    mono = head + n1 + gap1 + n2 + gap2 + n3 + tail
    return _to_stereo_pcm(mono, channels)


def generate_ping_pong_pcm(sample_rate: int = PYTGCALLS_RATE,
                            channels: int = PYTGCALLS_CHANNELS) -> bytes:
    """Alias giữ tên cũ cho tương thích với code legacy."""
    return generate_news_stinger_pcm(sample_rate=sample_rate, channels=channels)


def pad_tts_pcm_head(pcm_data: bytes, duration_s: float = 0.05,
                     sample_rate: int = PYTGCALLS_RATE, channels: int = PYTGCALLS_CHANNELS) -> bytes:
    """Helper: Đệm 0.05s khoảng lặng vào ĐẦU dữ liệu giọng đọc TTS.
    Dùng hàm này đệm PCM giọng đọc trước khi gọi play_pcm() để triệt tiêu 100% tiếng pip.
    """
    if not pcm_data:
        return b""
    silence_bytes = _to_stereo_pcm(_silence(duration_s, sample_rate), channels)
    return silence_bytes + pcm_data