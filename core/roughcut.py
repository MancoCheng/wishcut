#!/usr/bin/env python3
"""
口播粗剪与候选帧核对工具：
1. build：按 cuts.json 生成剪映/FCP/达芬奇通用分段 FCPXML 1.9 + SRT 字幕 + 可选快速预览 MP4。
   - 自动 48kHz 音频重采样（杜绝 44.1kHz/96kHz 崩溃）
   - 自动探测硬件解码/编码（macOS VideoToolbox / NVIDIA NVENC / 通用 CPU 兜底）
   - 支持 `--no-render` 秒出剪映工程（逃生舱模式）
2. sheet：按起止时间段批量抽帧拼图，带精确秒码，跨平台字体安全兜底（不再写死 macOS Monaco.ttf）。
"""
import argparse
import concurrent.futures as cf
import json
import subprocess
import tempfile
import xml.etree.ElementTree as et
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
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


def fmt_srt(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    hh, rem = divmod(ms, 3600000)
    mm, rem = divmod(rem, 60000)
    ss, ms = divmod(rem, 1000)
    return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"


def build_fcpxml(cfg: dict, src: Path, src_w: int, src_h: int, src_frames: int, fps: int, clips: list, out_dir: Path) -> str:
    t = lambda f: f"{f}/{fps}s"
    total_f = sum(c["n"] for c in clips)
    root = et.Element("fcpxml", version="1.9")
    res = et.SubElement(root, "resources")
    et.SubElement(
        res, "format", id="r1", name=f"FFVideoFormat{src_w}x{src_h}p{fps}",
        frameDuration=f"1/{fps}s", width=str(src_w), height=str(src_h), colorSpace="1-1-1 (Rec. 709)",
    )
    asset = et.SubElement(
        res, "asset", id="r2", name=src.stem, start=t(0), duration=t(src_frames),
        hasVideo="1", hasAudio="1", format="r1", audioSources="1", audioChannels="2", audioRate="48000",
    )
    et.SubElement(asset, "media-rep", kind="original-media", src=src.as_uri())
    lib = et.SubElement(root, "library", location=out_dir.as_uri() + "/")
    ev = et.SubElement(lib, "event", name=cfg.get("event_name", cfg["project_name"]))
    proj = et.SubElement(ev, "project", name=cfg["project_name"])
    seq = et.SubElement(
        proj, "sequence", format="r1", duration=t(total_f), tcStart=t(0),
        tcFormat="NDF", audioLayout="stereo", audioRate="48k",
    )
    spine = et.SubElement(seq, "spine")
    for i, c in enumerate(clips, 1):
        et.SubElement(
            spine, "asset-clip", ref="r2", name=f"{i:02d} {c.get('title', 'clip')}",
            offset=t(c["pos"]), start=t(c["a"]), duration=t(c["n"]), format="r1",
        )
    et.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + et.tostring(root, encoding="unicode") + "\n"


def build_srt(clips: list, fps: int) -> str:
    rows, idx = [], 1
    for c in clips:
        caps = c.get("captions") or []
        for k, item in enumerate(caps):
            c_start_src = float(item[0])
            text = str(item[1]).strip()
            c_end_src = float(caps[k + 1][0]) if k + 1 < len(caps) else float(c["end"])
            t0 = (c["pos"] + max(0, round((c_start_src - float(c["start"])) * fps))) / fps
            t1 = (c["pos"] + min(c["n"], round((c_end_src - float(c["start"])) * fps))) / fps
            if t1 > t0 and text:
                rows.append(f"{idx}\n{fmt_srt(t0)} --> {fmt_srt(t1)}\n{text}\n")
                idx += 1
    return "\n".join(rows)


def cmd_build(plan_path: str | Path, out_dir: str | Path, no_render: bool = False):
    ff = env.find_tool("ffmpeg")
    caps = env.ffmpeg_capabilities()
    cfg = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    src = Path(cfg["source_video"]).expanduser().resolve()
    out_p = Path(out_dir).resolve()
    out_p.mkdir(parents=True, exist_ok=True)

    info = env.probe_media(src)
    fps = int(cfg.get("fps", round(info["fps"]) or 30))
    src_w, src_h = info["width"], info["height"]
    src_frames = int(round(info["duration"] * fps))
    out_w = int(cfg.get("out_width", src_w))
    out_h = int(cfg.get("out_height", src_h))

    clips, pos = [], 0
    for c in cfg["cuts"]:
        a = int(round(float(c["start"]) * fps))
        b = int(round(float(c["end"]) * fps))
        n = b - a
        if n <= 0:
            raise ValueError(f"无效剪辑区间：{c}")
        clips.append({**c, "a": a, "b": b, "n": n, "pos": pos})
        pos += n

    base = out_p / cfg["project_name"]
    fcpxml_path = base.with_suffix(".fcpxml")
    srt_path = base.with_suffix(".srt")
    fcpxml_path.write_text(build_fcpxml(cfg, src, src_w, src_h, src_frames, fps, clips, out_p), encoding="utf-8")
    srt_path.write_text(build_srt(clips, fps), encoding="utf-8")
    print(f"已导出工程：{fcpxml_path}\n已导出字幕：{srt_path}（总计 {pos / fps:.2f}s / {len(clips)} 段）")

    if no_render:
        return

    with tempfile.TemporaryDirectory(prefix="wishcut_rc_") as td:
        td_p = Path(td)
        # 无论源音频是 44.1k / 48k / 96k，一律先安全重采样为 48kHz 立体声 PCM
        wav_48k = td_p / "src_48k.wav"
        a_src = Path(cfg["source_wav"]).expanduser().resolve() if cfg.get("source_wav") else src
        _run([ff, "-y", "-v", "error", "-i", str(a_src), "-vn", "-ac", "2", "-ar", str(SR), "-c:a", "pcm_s24le", str(wav_48k)])
        rate, samples = wavfile.read(wav_48k)
        assert rate == SR
        spf = SR // fps
        ramp = np.linspace(0.0, 1.0, 192) ** 2  # 4ms 防爆音微淡入淡出

        seg_files, audio_parts = [], []
        hw_args = ["-hwaccel", caps["hwaccel"]] if caps["hwaccel"] else []

        for idx, c in enumerate(clips):
            s0, s1 = c["a"] * spf, c["b"] * spf
            part = samples[s0:s1].copy()
            if len(part) > 400:
                part[:192] = (part[:192] * ramp[:, None]).round().astype(part.dtype)
                part[-192:] = (part[-192:] * ramp[::-1, None]).round().astype(part.dtype)
            audio_parts.append(part)

            seg_mp4 = td_p / f"seg_{idx:03d}.mp4"
            pre = max(0.0, (c["a"] - max(6, fps // 5)) / fps)
            skip_f = int(round((c["a"] / fps - pre) * fps))
            flt = (
                f"fps=fps={fps}:start_time=0:round=near,"
                f"trim=start_frame={skip_f}:end_frame={skip_f + c['n']},"
                f"setpts=N/({fps}*TB),scale={out_w}:{out_h}:flags=lanczos,setsar=1,format=yuv420p"
            )
            _run([
                ff, "-y", "-v", "error", *hw_args, "-ss", f"{pre:.6f}", "-i", str(src),
                "-map", "0:v:0", "-vf", flt, "-an", "-frames:v", str(c["n"]),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-video_track_timescale", "60000", "-bf", "0", str(seg_mp4),
            ])
            seg_files.append(seg_mp4)

        pcm = td_p / "mix.wav"
        wavfile.write(pcm, SR, np.concatenate(audio_parts))
        manifest = td_p / "list.ffconcat"
        manifest.write_text("ffconcat version 1.0\n" + "".join(
            f"file '{p}'\nduration {c['n'] / fps:.9f}\n" for c, p in zip(clips, seg_files)
        ), encoding="utf-8")

        mp4_path = base.with_suffix(".mp4")
        _run([
            ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(manifest), "-i", str(pcm),
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
            "-c:a", caps["a_encoder"], "-b:a", "320k", "-ar", str(SR),
            "-movflags", "+faststart", "-video_track_timescale", "60000", "-movie_timescale", "60000",
            str(mp4_path),
        ])
        print(f"已导出粗剪预览片：{mp4_path}")


def cmd_sheet(video_path: str | Path, spans_str: str, out_path: str | Path, cols: int = 8, tile_w: int = 180):
    ff = env.find_tool("ffmpeg")
    caps = env.ffmpeg_capabilities()
    video = Path(video_path).expanduser().resolve()
    info = env.probe_media(video)
    dw, dh = info["width"], info["height"]
    tile_h = int(round(tile_w * dh / dw))
    if tile_h % 2:
        tile_h += 1

    windows = []
    for part in spans_str.split(","):
        a_s, b_s = part.strip().split("-")
        s, e = float(a_s), float(b_s)
        fracs = [i / max(1, cols - 1) for i in range(cols)]
        windows.append([max(0.0, (s - 0.12) + f * ((e - s) + 0.24)) for f in fracs])

    hw_args = ["-hwaccel", caps["hwaccel"]] if caps["hwaccel"] else []

    def fetch(times):
        st = max(0.0, times[0] - 0.06)
        local = [t - st for t in times]
        sel = f"isnan(prev_selected_t)*gte(t,{local[0]:.4f})" + "".join(
            f"+lt(prev_selected_t,{t:.4f})*gte(t,{t:.4f})" for t in local[1:]
        )
        cmd = [
            ff, "-v", "error", *hw_args, "-ss", f"{st:.4f}", "-i", str(video),
            "-t", f"{times[-1] - st + 0.2:.4f}",
            "-vf", f"select='{sel}',scale={tile_w}:{tile_h}:flags=fast_bilinear",
            "-an", "-frames:v", str(len(times)), "-fps_mode", "passthrough",
            "-c:v", "rawvideo", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
        ]
        raw = subprocess.check_output(cmd)
        sz = tile_w * tile_h * 3
        return [(t, Image.frombytes("RGB", (tile_w, tile_h), raw[i * sz : (i + 1) * sz]))
                for i, t in enumerate(times) if (i + 1) * sz <= len(raw)]

    try:
        font = env.load_font("ChillDuanSans_CondensedBold.otf", 15)
    except Exception:
        font = ImageFont.load_default()

    row_h = tile_h + 24
    sheet = Image.new("RGB", (cols * tile_w, row_h * len(windows)), (14, 15, 20))
    draw = ImageDraw.Draw(sheet)
    with cf.ThreadPoolExecutor(max_workers=min(4, len(windows))) as pool:
        for r_i, frames in enumerate(pool.map(fetch, windows)):
            for c_i, (t, pic) in enumerate(frames):
                sheet.paste(pic, (c_i * tile_w, r_i * row_h))
                draw.text((c_i * tile_w + 5, r_i * row_h + tile_h + 3), f"{t:.2f}s", fill=(245, 245, 245), font=font)

    out_p = Path(out_path).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_p, quality=91)
    print(f"已输出候选核对拼图：{out_p}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="wishcut 口播粗剪与候选帧核对")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_b = sub.add_parser("build", help="按 cuts.json 生成 FCPXML 1.9 + SRT + 可选预览 MP4")
    p_b.add_argument("--plan", required=True)
    p_b.add_argument("--out-dir", required=True)
    p_b.add_argument("--no-render", action="store_true")

    p_s = sub.add_parser("sheet", help="批量抽帧带秒码拼图，秒挑口播眼神与停顿")
    p_s.add_argument("--video", required=True)
    p_s.add_argument("--spans", required=True)
    p_s.add_argument("--out", required=True)
    p_s.add_argument("--cols", type=int, default=8)
    p_s.add_argument("--tile-w", type=int, default=180)

    args = ap.parse_args()
    if args.cmd == "build":
        cmd_build(args.plan, args.out_dir, no_render=args.no_render)
    elif args.cmd == "sheet":
        cmd_sheet(args.video, args.spans, args.out, cols=args.cols, tile_w=args.tile_w)
