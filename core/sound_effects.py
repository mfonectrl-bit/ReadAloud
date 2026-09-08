# -*- coding: utf-8 -*-
"""
core/sound_effects.py — Sinh các đoạn âm thanh ngắn (hiệu ứng chuyển tiếp)
TRỰC TIẾP bằng sóng sine, KHÔNG dùng file audio bên ngoài — giữ đúng triết
lý đã chốt ở core/background_music.py (bỏ hẳn file local kèm project vì
giới hạn dung lượng build image Render/Railway).

Sinh thẳng ở đúng sample rate/channels PyTgCalls cần (48kHz stereo s16le)
nên dùng ngay với VoiceManager.play_pcm(), KHÔNG cần qua
core/audio_convert.py (khác với PCM từ TTS — nguồn đó là 24kHz mono, phải
resample).
"""
import array
import math

PYTGCALLS_RATE = 48000
PYTGCALLS_CHANNELS = 2


def _tone_samples(freq: float, duration_s: float, sample_rate: int,
                  amplitude: float = 0.45, fade_s: float = 0.012) -> list:
    """1 tiếng sine đơn, có fade in/out để tránh click."""
    n = int(sample_rate * duration_s)
    fade = max(1, int(sample_rate * fade_s))
    samples = []
    for i in range(n):
        env = 1.0
        if i < fade:
            env = i / fade
        elif i > n - fade:
            env = (n - i) / fade
        # Thêm harmonic nhẹ (octave) cho "dày" hơn, dễ nghe trên loa yếu
        fundamental = math.sin(2 * math.pi * freq * i / sample_rate)
        harmonic = 0.25 * math.sin(2 * math.pi * freq * 2 * i / sample_rate)
        val = amplitude * env * (fundamental + harmonic)
        samples.append(int(max(-1.0, min(1.0, val)) * 32767))
    return samples


def _silence(duration_s: float, sample_rate: int) -> list:
    return [0] * int(sample_rate * duration_s)


def _to_stereo_pcm(mono: list, channels: int) -> bytes:
    buf = array.array("h")
    for s in mono:
        for _ in range(channels):
            buf.append(s)
    return buf.tobytes()


def generate_ping_pong_pcm(sample_rate: int = PYTGCALLS_RATE,
                            channels: int = PYTGCALLS_CHANNELS) -> bytes:
    """Giữ tên cũ cho tương thích — giờ gọi news stinger."""
    return generate_news_stinger_pcm(sample_rate=sample_rate, channels=channels)


def generate_news_stinger_pcm(sample_rate: int = PYTGCALLS_RATE,
                               channels: int = PYTGCALLS_CHANNELS) -> bytes:
    """PCM s16le ~0.9s — stinger 3 nốt lên (C5–E5–G5) kiểu bản tin TV/radio.

    Rõ hơn ping-pong cũ (~0.35s, 2 nốt yếu):
    - Biên độ cao hơn, có harmonic
    - 3 nốt hợp âm major, dễ nhận là "tin sắp đọc"
    - Kết bằng nốt dài hơn một chút
    """
    # C5=523.25, E5=659.25, G5=783.99
    n1 = _tone_samples(523.25, 0.18, sample_rate, amplitude=0.42)
    gap1 = _silence(0.04, sample_rate)
    n2 = _tone_samples(659.25, 0.18, sample_rate, amplitude=0.48)
    gap2 = _silence(0.04, sample_rate)
    n3 = _tone_samples(783.99, 0.32, sample_rate, amplitude=0.52)
    # tail silence nhỏ để stream_end không cắt đuôi
    tail = _silence(0.08, sample_rate)
    mono = n1 + gap1 + n2 + gap2 + n3 + tail
    return _to_stereo_pcm(mono, channels)
