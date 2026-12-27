#!/usr/bin/env python3
"""
音频处理核心：
1. prepare：自动区分「单轨直录（跳过对齐，可选响度拉平）」与「双轨外录（±120s 宽范围互相关毫秒级对齐 + 无损合轨）」，
   统一重采样至 48kHz，杜绝非 48kHz 素材断言崩溃。
2. sfx：音效波形峰值自动对齐画面事件帧，支持音效池轮换防循环感。
3. swells / mix：配乐推起点自动检测 + 人声段自动压低（ducking）+ 防削波限幅 + LUFS 响度统一。
"""
import argparse
import json
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent.parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))
from core import env

SR = 48000


def _run(cmd: list):
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg 失败 (code {res.returncode}): {res.stderr[-800:]}")
    return res


def measure_lufs(media_path: str | Path) -> float:
    ff = env.find_tool("ffmpeg")
    proc = subprocess.run(
        [ff, "-i", str(media_path), "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    for line in reversed(proc.stderr.splitlines()):
        if "I:" in line and "LUFS" in line:
            try:
                return float(line.split("I:")[1].split("LUFS")[0].strip())
            except ValueError:
                pass
    return -24.0


def load_pcm_f32(path: str | Path, ss: float | None = None, dur: float | None = None, sr: int = SR, ch: int = 2) -> np.ndarray:
    ff = env.find_tool("ffmpeg")
    cmd = [ff, "-v", "error"]
    if ss is not None:
        cmd += ["-ss", f"{ss:.4f}"]
    if dur is not None:
        cmd += ["-t", f"{dur:.4f}"]
    cmd += ["-i", str(path), "-vn", "-ac", str(ch), "-ar", str(sr), "-f", "f32le", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    x = np.frombuffer(raw, np.float32).copy()
    return x.reshape(-1, ch) if ch > 1 else x


def write_wav_s16(path: str | Path, x: np.ndarray, sr: int = SR):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if x.ndim == 1:
        x = np.stack([x, x], axis=1)
    with wave.open(str(p), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((np.clip(x, -1.0, 1.0) * 32767.0).astype("<i2").tobytes())


def soft_limiter(x: np.ndarray, ceiling: float = 0.94) -> np.ndarray:
    peak = float(np.abs(x).max()) if len(x) else 0.0
    if peak <= ceiling:
        return x
    return np.tanh(x / max(peak, 1e-6) * 1.35) * ceiling


def measure_dual_offset(video_wav: Path, ext_wav: Path, max_lag_sec: float = 120.0) -> tuple[int, float, float]:
    """宽范围互相关测量偏移量（支持最大 ±120s 启停差），返回 (lag_samples, drift_ms, confidence)。"""
    sr_p, p = wavfile.read(video_wav)
    sr_d, d = wavfile.read(ext_wav)
    if sr_p != SR or sr_d != SR:
        raise ValueError(f"期望 48kHz PCM，实得 {sr_p}/{sr_d}")
    p = p.astype(np.float64) / 32768.0
    d = d.astype(np.float64) / 32768.0

    b, a = signal.butter(4, [300.0 / 24000.0, 3400.0 / 24000.0], btype="band")
    bp_p = signal.filtfilt(b, a, p)
    bp_d = signal.filtfilt(b, a, d)

    # 8kHz 粗搜（最多取前 300s，放宽到 ±max_lag_sec）
    ds = 6
    sr8 = SR // ds
    win_len = min(len(bp_p), len(bp_d), 300 * SR)
    p8 = signal.decimate(bp_p[:win_len], ds)
    d8 = signal.decimate(bp_d[:win_len], ds)
    corr = signal.correlate(d8, p8, mode="full", method="fft")
    lags = signal.correlation_lags(len(d8), len(p8), mode="full")
    mask = np.abs(lags) <= int(max_lag_sec * sr8)
    valid_corr = corr[mask]
    valid_lags = lags[mask]
    best_i = int(np.argmax(valid_corr))
    coarse_lag = valid_lags[best_i] / sr8

    # 全片多点 48kHz 精搜
    dur = min(len(bp_p), len(bp_d)) / SR
    step = max(15, int(dur // 12))
    pts = []
    for t in range(5, max(10, int(dur) - 18), step):
        w = min(20 * SR, len(bp_p) - t * SR)
        if w < 4 * SR:
            continue
        p_s = bp_p[t * SR : t * SR + w]
        d_center = int((t + coarse_lag) * SR)
        pad = SR  # ±1s 精搜窗口
        if d_center - pad < 0 or d_center + w + pad > len(bp_d):
            continue
        d_s = bp_d[d_center - pad : d_center + w + pad]
        c = signal.correlate(d_s, p_s, mode="valid", method="fft")
        idx = int(np.argmax(c))
        denom = np.sqrt(np.sum(p_s ** 2) * np.sum(d_s[idx : idx + w] ** 2)) + 1e-12
        r = float(c[idx] / denom)
        lag_samples = (d_center - pad + idx) - t * SR
        if r > 0.12:
            pts.append((t + w / (2 * SR), lag_samples, r))

    if not pts:
        # 检查粗搜归一化相关度，避免完全无关的音频瞎对齐
        return int(round(coarse_lag * SR)), 0.0, 0.0

    med_samples = int(round(np.median([x[1] for x in pts])))
    med_conf = float(np.median([x[2] for x in pts]))
    drift_ms = 0.0
    if len(pts) >= 2:
        ts = np.array([x[0] for x in pts])
        offs = np.array([x[1] / SR for x in pts])
        slope, _ = np.polyfit(ts, offs, 1)
        drift_ms = float(slope * dur * 1000.0)
    return med_samples, drift_ms, med_conf


def prepare_media(
    video: str | Path,
    out_video: str | Path,
    audio: str | Path | None = None,
    out_wav: str | Path | None = None,
    target_lufs: float = -17.0,
    highpass: int = 75,
    max_lag_sec: float = 120.0,
    normalize_single: bool = True,
) -> dict:
    """
    智能音画准备入口：
    - 若未提供外部 `audio`（单轨直录，如 Pocket 3 / 手机直录）：自动跳过双轨对齐；可选做轻量响度标准化。
    - 若提供外部 `audio`（双轨外录，如手机 + DJI Mic 独立 WAV）：执行宽范围互相关毫秒级对齐 + 无损视频直拷合轨。
    """
    ff = env.find_tool("ffmpeg")
    caps = env.ffmpeg_capabilities()
    video_p = Path(video).resolve()
    out_v = Path(out_video).resolve()
    out_v.parent.mkdir(parents=True, exist_ok=True)
    v_info = env.probe_media(video_p)
    vid_dur = v_info["duration"]

    if audio is None:
        # 路径 1：单轨直录（不写死双轨！）
        in_lufs = measure_lufs(video_p)
        if not normalize_single:
            return {"mode": "single_passthrough", "video": str(video_p), "lufs": in_lufs}
        gain_db = max(-6.0, min(18.0, target_lufs - in_lufs))
        af = []
        if highpass > 0:
            af.append(f"highpass=f={highpass}")
        af += [f"volume={gain_db:+.2f}dB", "alimiter=limit=0.891:level=false:attack=3:release=50:latency=true"]
        _run([
            ff, "-y", "-v", "error", "-i", str(video_p),
            "-map", "0:v:0", "-map", "0:a:0",
            "-c:v", "copy", "-af", ",".join(af),
            "-c:a", caps["a_encoder"], "-b:a", "320k", "-ar", str(SR), "-ac", "2",
            "-movflags", "+faststart", str(out_v),
        ])
        if out_wav:
            _run([ff, "-y", "-v", "error", "-i", str(out_v), "-vn", "-ac", "2", "-ar", str(SR), "-c:a", "pcm_s24le", str(out_wav)])
        return {"mode": "single_normalized", "video": str(out_v), "in_lufs": in_lufs, "out_lufs": measure_lufs(out_v)}

    # 路径 2：双轨外录自动毫秒对齐
    audio_p = Path(audio).resolve()
    with tempfile.TemporaryDirectory(prefix="wishcut_sync_") as td:
        td_p = Path(td)
        p_wav = td_p / "cam.wav"
        d_wav = td_p / "ext.wav"
        _run([ff, "-y", "-v", "error", "-i", str(video_p), "-vn", "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(p_wav)])
        _run([ff, "-y", "-v", "error", "-i", str(audio_p), "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(d_wav)])

        lag_samples, drift_ms, conf = measure_dual_offset(p_wav, d_wav, max_lag_sec=max_lag_sec)
        if conf < 0.12:
            raise RuntimeError(
                f"双轨音频相关性过低（confidence={conf:.3f}），无法可靠自动对齐。"
                f"请确认两段素材为同一次录制且启停间隔在 ±{int(max_lag_sec)} 秒以内。"
            )
        if abs(drift_ms) > 35.0:
            print(f"[警告] 检测到长录制时钟漂移 {drift_ms:+.1f}ms，建议检查外录与相机采样率是否一致。", flush=True)

        in_lufs = measure_lufs(audio_p)
        gain_db = max(-6.0, min(24.0, target_lufs - in_lufs))
        filters = []
        if lag_samples < 0:
            filters.append(f"adelay={-lag_samples}S:all=1")
        elif lag_samples > 0:
            filters.append(f"atrim=start_sample={lag_samples},asetpts=PTS-STARTPTS")
        if highpass > 0:
            filters.append(f"highpass=f={highpass}")
        filters += [
            f"volume={gain_db:+.2f}dB",
            "alimiter=limit=0.891:level=false:attack=3:release=50:latency=true",
            f"apad,atrim=0:{vid_dur:.6f}",
        ]
        aligned_wav = Path(out_wav).resolve() if out_wav else (td_p / "aligned.wav")
        aligned_wav.parent.mkdir(parents=True, exist_ok=True)
        _run([ff, "-y", "-v", "error", "-i", str(audio_p), "-af", ",".join(filters),
              "-ac", "2", "-ar", str(SR), "-c:a", "pcm_s24le", str(aligned_wav)])
        _run([
            ff, "-y", "-v", "error", "-i", str(video_p), "-i", str(aligned_wav),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", caps["a_encoder"], "-b:a", "320k", "-ar", str(SR), "-ac", "2",
            "-movflags", "+faststart", "-shortest", str(out_v),
        ])
        out_lufs = measure_lufs(aligned_wav)
        return {
            "mode": "dual_synced",
            "video": str(out_v),
            "offset_sec": round(lag_samples / SR, 5),
            "drift_ms": round(drift_ms, 2),
            "confidence": round(conf, 3),
            "out_lufs": out_lufs,
        }


def find_swells(music_path: str | Path, top: int = 8, gap: float = 4.0) -> list[dict]:
    """检测配乐明显推起（副歌/鼓组进）的时刻，方便对准关键金句。"""
    sr, hop = 8000, 800
    x = load_pcm_f32(music_path, sr=sr, ch=1)
    nb = len(x) // hop
    if nb < 40:
        return []
    rms = np.sqrt((x[: nb * hop].reshape(nb, hop) ** 2).mean(1) + 1e-10)
    db = 20.0 * np.log10(rms)
    win = 20
    after = np.convolve(db, np.ones(win) / win, "full")[win - 1 : nb + win - 1]
    before = np.concatenate([np.full(win, db[:win].mean()), np.convolve(db, np.ones(win) / win, "valid")])[:nb]
    rise = after - before
    picks = []
    for i in np.argsort(-rise):
        if rise[i] < 2.5 or len(picks) >= top:
            break
        if all(abs(i - j) * 0.1 >= gap for j in picks):
            picks.append(int(i))
    return [{"t": round(i * 0.1, 2), "rise_db": round(float(rise[i]), 2)} for i in sorted(picks)]


def render_sfx_and_mix(
    voice_path: str | Path | None,
    duration: float,
    out_wav: str | Path,
    sfx_cfg: dict | None = None,
    music_cfg: dict | None = None,
    base_dir: Path | None = None,
    voice_offset: float = 0.0,
) -> Path:
    """将人声 + 峰值对齐音效 + 人声自动压低配乐混成 48kHz 立体声 WAV。"""
    n = int(round(duration * SR))
    mix = np.zeros((n, 2), np.float32)
    voice = np.zeros((n, 2), np.float32)
    if voice_path:
        v = load_pcm_f32(voice_path, ss=voice_offset if voice_offset > 0 else None, dur=duration)
        m = min(len(v), n)
        voice[:m] = v[:m]
        mix[:m] += v[:m]

    def resolve_p(p_str: str) -> Path:
        p = Path(p_str).expanduser()
        return p if p.is_absolute() or base_dir is None else (base_dir / p).resolve()

    # 1. 峰值对齐音效
    if sfx_cfg and sfx_cfg.get("items"):
        pools = {k: [resolve_p(f) for f in v] for k, v in sfx_cfg.get("pools", {}).items()}
        used, last, cache = {}, {}, {}
        for it in sorted(sfx_cfg["items"], key=lambda x: x["t"]):
            if it.get("pool") and it["pool"] in pools and pools[it["pool"]]:
                files = pools[it["pool"]]
                idx = used.get(it["pool"], 0)
                f = files[idx % len(files)]
                if len(files) > 1 and f == last.get(it["pool"]):
                    idx += 1
                    f = files[idx % len(files)]
                used[it["pool"]], last[it["pool"]] = idx + 1, f
            else:
                f = resolve_p(it["file"])
            if not f.exists():
                continue
            if f not in cache:
                cache[f] = load_pcm_f32(f)
            fx = cache[f] * (10.0 ** (float(it.get("db", -13.0)) / 20.0))
            align = it.get("align", "peak")
            pk = int(np.argmax(np.abs(fx[: int(SR * 0.45)]).max(1))) if (align == "peak" and len(fx)) else 0
            i0 = int(round(float(it["t"]) * SR)) - pk
            a, b = max(0, i0), min(n, i0 + len(fx))
            if b > a:
                mix[a:b] += fx[a - i0 : b - i0]

    # 2. 配乐 + 人声自动压低（ducking）
    if music_cfg and music_cfg.get("pieces"):
        bus_db = float(music_cfg.get("bus_db", -16.0))
        duck_db = float(music_cfg.get("duck_db", -5.0))
        # 计算人声包络（50ms 窗口）
        hop = SR // 20
        nb = max(1, n // hop)
        v_rms = np.sqrt((voice[: nb * hop].mean(1).reshape(nb, hop) ** 2).mean(1) + 1e-10)
        speaking = (20.0 * np.log10(v_rms) > -38.0).astype(np.float32)
        speaking = np.convolve(speaking, np.ones(7) / 7.0, mode="same")
        duck_env = np.interp(np.arange(n), np.arange(nb) * hop, speaking)
        duck_gain = (10.0 ** (duck_db / 20.0)) ** duck_env

        bgm_bus = np.zeros((n, 2), np.float32)
        for pc in music_cfg["pieces"]:
            f = resolve_p(pc["file"])
            if not f.exists():
                continue
            t0, t1 = float(pc["t0"]), float(pc["t1"])
            dur_p = max(0.0, t1 - t0)
            if dur_p <= 0:
                continue
            seg = load_pcm_f32(f, ss=float(pc.get("song_start", 0.0)), dur=dur_p)
            seg *= 10.0 ** ((bus_db + float(pc.get("gain", 0.0))) / 20.0)
            fi = int(round(float(pc.get("fade_in", 0.15)) * SR))
            fo = int(round(float(pc.get("fade_out", 0.35)) * SR))
            if fi > 1 and len(seg) > fi:
                seg[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
            if fo > 1 and len(seg) > fo:
                seg[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]
            i0 = int(round(t0 * SR))
            a, b = max(0, i0), min(n, i0 + len(seg))
            if b > a:
                bgm_bus[a:b] += seg[a - i0 : b - i0]
        mix += bgm_bus * duck_gain[:, None]

    out_p = Path(out_wav).resolve()
    write_wav_s16(out_p, soft_limiter(mix))
    return out_p


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="wishcut 音频工具：单/双轨自动准备与配乐推起点检测")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_prep = sub.add_parser("prepare", help="自动区分单轨直录或双轨外录，输出规范化音画素材")
    p_prep.add_argument("--video", required=True)
    p_prep.add_argument("--audio", default=None, help="可选：外录麦克风独立音频（不填则自动走单轨模式）")
    p_prep.add_argument("--out-video", required=True)
    p_prep.add_argument("--out-wav", default=None)
    p_prep.add_argument("--target-lufs", type=float, default=-17.0)
    p_prep.add_argument("--max-lag", type=float, default=120.0)
    p_prep.add_argument("--no-normalize", action="store_true")

    p_sw = sub.add_parser("swells", help="检测配乐明显推起（副歌/鼓组进）时刻")
    p_sw.add_argument("music")
    p_sw.add_argument("--top", type=int, default=8)

    args = ap.parse_args()
    if args.cmd == "prepare":
        res = prepare_media(
            args.video, args.out_video, args.audio, args.out_wav,
            target_lufs=args.target_lufs, max_lag_sec=args.max_lag,
            normalize_single=not args.no_normalize,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "swells":
        print(json.dumps(find_swells(args.music, top=args.top), ensure_ascii=False, indent=2))
