# -*- coding: utf-8 -*-
"""
core/sound_effects.py — Sinh các đoạn âm thanh ngắn (hiệu ứng chuyển tiếp)
TRỰC TIẾP bằng sóng sine, KHÔNG dùng file audio bên ngoài — giữ đúng triết
lý đã chốt ở core/background_music.py (bỏ hẳn file local kèm project vì
giới hạn dung lượng build image Render/Railway).

Sinh thẳng ở đúng sample rate/channels PyTgCalls cần (48kHz stereo s16le)
nên dùng ngay với VoiceManager.play_pcm(), KHÔNG cần qua
core/audio_convert.py.
"""
import array
import math

PYTGCALLS_RATE = 48000
PYTGCALLS_CHANNELS = 2


def _tone_samples(freq: float, duration_s: float, sample_rate: int,
                  amplitude: float = 0.45, fade_s: float = 0.012) -> list:
    """1 tiếng sine đơn, có fade in/out để tránh click/pôp âm thanh."""
    n = int(sample_rate * duration_s)
    fade = max(1, int(sample_rate * fade_s))
    samples = []
    for i in range(n):
        env = 1.0
        if i < fade:
            env = i / fade
        elif i > n - fade:
            env = (n - i) / fade
        # Thêm harmonic nhẹ (octave) cho âm thanh "dày" và ấm hơn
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
    """PCM s16le ~0.5s — 3 nốt bíp rõ ràng (C5 -> E5 -> G5) ngắt quãng chuẩn,
    mượt mà, không còn tiếng bíp nhỏ đệm đầu hay bị giật âm thanh.
    """
    # Bổ sung khoảng lặng cực ngắn (0.02s) đệm đầu để tránh pop/click codec khi khởi tạo stream
    head = _silence(0.02, sample_rate)
    
    n1 = _tone_samples(523.25, 0.09, sample_rate, amplitude=0.42, fade_s=0.015)  # Nốt C5
    gap1 = _silence(0.04, sample_rate)
    n2 = _tone_samples(659.25, 0.09, sample_rate, amplitude=0.45, fade_s=0.015)  # Nốt E5
    gap2 = _silence(0.04, sample_rate)
    n3 = _tone_samples(783.99, 0.18, sample_rate, amplitude=0.50, fade_s=0.020)  # Nốt G5
    tail = _silence(0.05, sample_rate)

    mono = head + n1 + gap1 + n2 + gap2 + n3 + tail
    return _to_stereo_pcm(mono, channels)


def generate_ping_pong_pcm(sample_rate: int = PYTGCALLS_RATE,
                            channels: int = PYTGCALLS_CHANNELS) -> bytes:
    """Alias giữ tên cũ cho tương thích với code legacy nếu có gọi."""
    return generate_news_stinger_pcm(sample_rate=sample_rate, channels=channels)