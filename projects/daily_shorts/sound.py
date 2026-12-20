"""Procedural sound design for Shorts: a ducked beat bed, whooshes on cuts and impact hits.

Everything is synthesised with NumPy (no samples, no licences). Output is 48 kHz stereo WAV.
"""
from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import numpy as np

SR = 48000
BPM = 100
BEAT = 60 / BPM
# Bass line (Hz) per bar: Am - F - C - G, one octave below the usual pop progression.
BASS = [55.0, 43.65, 65.41, 49.0]


# Broadcast-style voice chain: remove rumble, tame boxiness, add presence and air, compress gently,
# and a very short room reflection so the TTS voice sounds recorded rather than synthetic.
VOICE_CHAIN = ("highpass=f=80,equalizer=f=250:t=q:w=1.2:g=-2.5,equalizer=f=3200:t=q:w=1.0:g=3,"
               "highshelf=f=9000:g=2,acompressor=threshold=-20dB:ratio=3:attack=4:release=90:makeup=2,"
               "aecho=0.85:0.4:18|29:0.10|0.06")


def load_mono(path: Path, af: str | None = None) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "error", "-i", str(path)] + (["-af", af] if af else [])
    raw = subprocess.run(cmd + ["-f", "f32le", "-ac", "1", "-ar", str(SR), "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).copy()


def _env(n: int, attack: float, decay: float) -> np.ndarray:
    t = np.arange(n) / SR
    return np.minimum(1, t / max(attack, 1e-4)) * np.exp(-t / decay)


def _lowpass(x: np.ndarray, cutoff: np.ndarray | float) -> np.ndarray:
    """One-pole low-pass with a per-sample (sweepable) cutoff."""
    a = np.exp(-2 * np.pi * np.broadcast_to(np.asarray(cutoff, np.float64), x.shape) / SR)
    y, prev = np.empty_like(x), 0.0
    for i in range(len(x)):  # short sounds only (< 1 s), so a Python loop is fine
        prev = (1 - a[i]) * x[i] + a[i] * prev
        y[i] = prev
    return y


def kick() -> np.ndarray:
    n = int(0.28 * SR)
    t = np.arange(n) / SR
    freq = 45 + 75 * np.exp(-t / 0.035)
    return np.sin(2 * np.pi * np.cumsum(freq) / SR) * _env(n, 0.002, 0.11)


def hat(rng) -> np.ndarray:
    n = int(0.05 * SR)
    noise = rng.standard_normal(n)
    return (noise - _lowpass(noise, 7000)) * _env(n, 0.001, 0.012)


def whoosh(rng, length: float = 0.42) -> np.ndarray:
    n = int(length * SR)
    t = np.linspace(0, 1, n)
    noise = rng.standard_normal(n)
    band = _lowpass(noise, 300 + 5000 * np.sin(np.pi * t) ** 2) - _lowpass(noise, 150)
    return band * np.sin(np.pi * t) ** 2 / (np.abs(band).max() + 1e-6)


def impact(rng) -> np.ndarray:
    n = int(0.9 * SR)
    t = np.arange(n) / SR
    boom = np.sin(2 * np.pi * np.cumsum(30 + 50 * np.exp(-t / 0.08)) / SR) * _env(n, 0.002, 0.35)
    click = rng.standard_normal(n) * _env(n, 0.0005, 0.006)
    return 0.9 * boom + 0.25 * click


def bed(seconds: float, rng) -> np.ndarray:
    n = int(seconds * SR)
    out = np.zeros(n + SR)
    k, h = kick(), hat(rng)
    beats = int(seconds / BEAT) + 1
    for b in range(beats):
        s = int(b * BEAT * SR)
        out[s:s + len(k)] += 0.45 * k  # soft pulse, not a hip-hop kick
        off = int((b + 0.5) * BEAT * SR)
        out[off:off + len(h)] += 0.1 * h
    # Sustained bass, one note per bar (4 beats), with a soft second harmonic.
    bar = 4 * BEAT
    t = np.arange(n) / SR
    note = np.array(BASS)[(t // bar).astype(int) % len(BASS)]
    phase = 2 * np.pi * np.cumsum(note) / SR
    within = (t % bar) / bar
    bass_env = np.minimum(1, within * 40) * (1 - 0.5 * within)
    out[:n] += 0.22 * (np.sin(phase) + 0.3 * np.sin(2 * phase)) * bass_env
    return out[:n]


def _place(track: np.ndarray, sound: np.ndarray, at: float, gain: float) -> None:
    s = max(0, int(at * SR))
    e = min(len(track), s + len(sound))
    if e > s:
        track[s:e] += gain * sound[:e - s]


def mix(voice_path: Path, out_path: Path, seconds: float, cuts: list[float], hits: list[float]) -> Path:
    rng = np.random.default_rng(7)
    voice = load_mono(voice_path, VOICE_CHAIN)
    n = int(seconds * SR)
    voice = np.pad(voice, (0, max(0, n - len(voice))))[:n]

    music = bed(seconds, rng)
    # Duck the bed under speech: smoothed voice envelope -> up to 55 % reduction.
    win = int(0.08 * SR)
    env = np.convolve(np.abs(voice), np.ones(win) / win, "same")
    env = np.clip(env / (np.percentile(env, 95) + 1e-6), 0, 1)
    music *= 0.16 * (1 - 0.55 * env)
    fade = np.ones(n)
    fade[:int(0.05 * SR)] = np.linspace(0, 1, int(0.05 * SR))
    fade[-int(0.8 * SR):] = np.linspace(1, 0, int(0.8 * SR))

    sfx = np.zeros(n)
    w = whoosh(rng)
    for c in cuts:
        _place(sfx, w, c - 0.22, 0.10)
    imp = impact(rng)
    for h in hits:
        _place(sfx, imp, h, 0.30)

    out = voice + music * fade + sfx
    out = np.tanh(out * 1.1) / np.tanh(1.1)  # gentle limiter
    pcm = (np.clip(out, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(out_path), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes(np.repeat(pcm[:, None], 2, axis=1).tobytes())
    return out_path
