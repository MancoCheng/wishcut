#!/usr/bin/env python3
"""
Beat & drop analyzer for wishcut-beat-4corner (Python stdlib + FFmpeg).

Usage:
  python3 core/beats.py <audio_or_video> [--start 0.0] [--duration 12.0] [--drop 3.35] [--bpm 142.86] [--slots 16]
"""

import argparse
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import wave

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
try:
    from env import find_tool
    FFMPEG = find_tool("ffmpeg")
except Exception:
    FFMPEG = "ffmpeg"


def _setup_utf8():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def extract_wav(src_path, wav_path, start=0.0, duration=None, lowpass=None):
    cmd = [FFMPEG, "-y", "-v", "error"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", src_path]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", "22050"]
    if lowpass:
        cmd += ["-af", f"highpass=f=40,lowpass=f={lowpass}"]
    cmd += ["-c:a", "pcm_s16le", wav_path]
    subprocess.run(cmd, check=True)


def load_mono(wav_path):
    with wave.open(wav_path, "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        raw = w.readframes(n)
    samples = struct.unpack(f"<{n}h", raw)
    return sr, [s / 32768.0 for s in samples]


def compute_onset_curve(samples, sr, hop_ms=10):
    hop = int(sr * hop_ms / 1000)
    win = hop * 2
    rms = []
    for i in range(0, len(samples) - win, hop):
        seg = samples[i:i + win]
        rms.append(math.sqrt(sum(x * x for x in seg) / win))
    flux = [0.0] + [max(0.0, rms[i] - rms[i - 1]) for i in range(1, len(rms))]
    return rms, flux, hop / sr


def estimate_bpm(flux, dt, min_bpm=90, max_bpm=175):
    """Autocorrelation tempo estimator on onset flux (no numpy/librosa needed)."""
    n = len(flux)
    if n < 100:
        return 128.0
    mean_f = sum(flux) / n
    centered = [x - mean_f for x in flux]
    min_lag = max(1, int(round((60.0 / max_bpm) / dt)))
    max_lag = min(n // 2, int(round((60.0 / min_bpm) / dt)))
    best_lag = min_lag
    best_score = -1e18
    for lag in range(min_lag, max_lag + 1):
        # Evaluate single + double beat harmonic reinforcement
        s1 = sum(centered[i] * centered[i + lag] for i in range(n - lag))
        s2 = sum(centered[i] * centered[i + 2 * lag] for i in range(n - 2 * lag)) if 2 * lag < n else 0.0
        score = s1 + 0.5 * s2
        if score > best_score:
            best_score = score
            best_lag = lag
    return round(60.0 / (best_lag * dt), 2)


def detect_drop(rms, flux, dt, total_dur):
    """Detect main energy drop / transition in the first 1.5s .. 50% of clip."""
    lo = int(1.5 / dt)
    hi = min(len(rms) - 20, int(min(total_dur * 0.5, 6.0) / dt))
    if hi <= lo:
        return round(min(3.0, total_dur * 0.3), 3)
    win = int(0.6 / dt)
    best_i = lo
    best_ratio = -1.0
    for i in range(lo, hi):
        before = sum(rms[max(0, i - win):i]) / max(1, min(i, win))
        after = sum(rms[i:min(len(rms), i + win)]) / max(1, min(len(rms) - i, win))
        score = (after - before) / (before + 0.02) + 0.8 * flux[i]
        if score > best_ratio:
            best_ratio = score
            best_i = i
    # Snap to nearest local onset peak within +/- 80ms
    rad = int(0.08 / dt)
    snap_i = max(range(max(0, best_i - rad), min(len(flux), best_i + rad + 1)), key=lambda k: flux[k])
    return round(snap_i * dt, 3)


def main():
    _setup_utf8()
    ap = argparse.ArgumentParser(description="Analyze BGM beats & drop for wishcut-beat-4corner")
    ap.add_argument("audio", help="Path to audio or video file")
    ap.add_argument("--start", type=float, default=0.0, help="Audio start offset in seconds")
    ap.add_argument("--duration", type=float, default=None, help="Max duration to analyze")
    ap.add_argument("--bpm", type=float, default=None, help="Override BPM (skip auto-detection)")
    ap.add_argument("--drop", type=float, default=None, help="Override drop / freeze timestamp (seconds)")
    ap.add_argument("--slots", type=int, default=16, choices=[4, 8, 16], help="Number of corner beat slots (4, 8, or 16)")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory() as td:
        full_wav = os.path.join(td, "full.wav")
        kick_wav = os.path.join(td, "kick.wav")
        extract_wav(args.audio, full_wav, start=args.start, duration=args.duration)
        extract_wav(args.audio, kick_wav, start=args.start, duration=args.duration, lowpass=180)

        sr, full_s = load_mono(full_wav)
        _, kick_s = load_mono(kick_wav)
        dur = len(full_s) / sr
        rms, flux, dt = compute_onset_curve(full_s, sr, hop_ms=10)
        _, kflux, _ = compute_onset_curve(kick_s, sr, hop_ms=10)

        # Combine full-band + low-band onset flux
        comb_flux = [0.6 * f + 0.4 * k for f, k in zip(flux, kflux)]
        bpm = args.bpm if args.bpm else estimate_bpm(comb_flux, dt)
        beat_step = 60.0 / bpm
        drop_t = args.drop if args.drop is not None else detect_drop(rms, comb_flux, dt, dur)

        # Slot step: 16 slots = 1 beat/slot; 8 slots = 2 beats/slot; 4 slots = 4 beats/slot
        beats_per_slot = 16 // args.slots
        slot_step = beat_step * beats_per_slot
        slots = [round(drop_t + i * slot_step, 4) for i in range(args.slots)]
        recommended_end = round(min(dur, drop_t + 16 * beat_step + 0.06), 3)

        result = {
            "audio": os.path.abspath(args.audio),
            "audio_start": args.start,
            "audio_duration": round(dur, 3),
            "bpm": bpm,
            "beat_step": round(beat_step, 4),
            "freeze_time": drop_t,
            "slots_count": args.slots,
            "slot_step": round(slot_step, 4),
            "slots": slots,
            "recommended_total_duration": recommended_end,
            "corners": {
                "TL": slots[0:args.slots // 4],
                "TR": slots[args.slots // 4:args.slots // 2],
                "BL": slots[args.slots // 2:3 * args.slots // 4],
                "BR": slots[3 * args.slots // 4:args.slots],
            },
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
