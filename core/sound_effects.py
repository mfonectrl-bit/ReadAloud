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


def _tone_samples(freq: float, duration_s: float, sample_rate: int, amplitude: float = 0.35) -> list:
    """1 tiếng sine đơn, có fade in/out 10ms để tránh tiếng "tách" (click)
    do biên độ nhảy đột ngột ở đầu/cuối đoạn."""
    n = int(sample_rate * duration_s)
    fade = max(1, int(sample_rate * 0.01))
    samples = []
    for i in range(n):
        env = 1.0
        if i < fade:
            env = i / fade
        elif i > n - fade:
            env = (n - i) / fade
        val = amplitude * env * math.sin(2 * math.pi * freq * i / sample_rate)
        samples.append(int(val * 32767))
    return samples


def generate_ping_pong_pcm(sample_rate: int = PYTGCALLS_RATE,
                            channels: int = PYTGCALLS_CHANNELS) -> bytes:
    """PCM s16le cho tiếng "ping-pong" ngắn (~0.35s): 1 tiếng cao (ping) +
    khoảng lặng ngắn + 1 tiếng thấp hơn (pong). Dùng để báo hiệu đang
    chuyển từ NHẠC NỀN sang ĐỌC TIN (xem core/news_engine.py::
    _play_transition_chime) — KHÔNG dùng giữa các bản tin với nhau."""
    ping = _tone_samples(880.0, 0.15, sample_rate)   # A5 — "ping", cao
    gap = [0] * int(sample_rate * 0.05)
    pong = _tone_samples(587.0, 0.15, sample_rate)   # D5 — "pong", thấp hơn
    mono = ping + gap + pong
    buf = array.array("h")
    for s in mono:
        for _ in range(channels):
            buf.append(s)
    return buf.tobytes()
