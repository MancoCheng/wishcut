#!/usr/bin/env python3
"""
Fast-seek media scouter for wishcut-beat-4corner.

Usage:
  python3 core/scout.py <media_dir> --out <preview_dir>
  python3 core/scout.py --clip <video_path> --out <preview_dir> --count 10 [--start 0.0] [--end 10.0]
"""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
try:
    from env import find_tool
    FFMPEG = find_tool("ffmpeg")
    FFPROBE = find_tool("ffprobe")
except Exception:
    FFMPEG = "ffmpeg"
    FFPROBE = "ffprobe"

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".webp"}


def _setup_utf8():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _stamp_badge(img_path, label, fg_color=(255, 220, 96)):
    """Stamp a crisp index or timestamp badge onto a thumbnail via Pillow."""
    try:
        from PIL import Image, ImageDraw, ImageFont
        im = Image.open(img_path).convert("RGB")
        draw = ImageDraw.Draw(im)
        font_path = os.path.join(REPO_ROOT, "assets", "fonts", "Anton-Regular.ttf")
        try:
            font = ImageFont.truetype(font_path, 20) if os.path.exists(font_path) else ImageFont.load_default()
        except Exception:
            font = ImageFont.load_default()
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        pad_x, pad_y = 7, 3
        draw.rounded_rectangle(
            [6, 6, 6 + tw + pad_x * 2, 6 + th + pad_y * 2 + 2],
            radius=5,
            fill=(14, 18, 26),
        )
        draw.text((6 + pad_x - bbox[0], 6 + pad_y - bbox[1]), label, fill=fg_color, font=font)
        im.save(img_path, quality=90)
    except Exception:
        pass


def probe_media(path):
    cmd = [
        FFPROBE, "-v", "error", "-select_streams", "v:0",
        "-show_entries",
        "format=duration:stream=width,height,codec_name,pix_fmt,color_range,color_space,color_transfer,color_primaries,r_frame_rate:stream_side_data=rotation",
        "-of", "json", path,
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    info = {
        "width": 0, "height": 0, "rotation": 0, "duration": 0.0,
        "pix_fmt": "", "color_range": "", "color_transfer": "", "is_hdr": False,
        "orientation": "unknown",
    }
    if res.returncode != 0 or not res.stdout.strip():
        return info
    data = json.loads(res.stdout)
    info["duration"] = round(float(data.get("format", {}).get("duration", 0) or 0), 3)
    streams = data.get("streams") or []
    if streams:
        st = streams[0]
        w = int(st.get("width", 0) or 0)
        h = int(st.get("height", 0) or 0)
        rot = 0
        for sd in st.get("side_data_list", []):
            if "rotation" in sd:
                rot = int(round(float(sd["rotation"])))
        eff_w, eff_h = (h, w) if abs(rot) in (90, 270) else (w, h)
        trc = st.get("color_transfer", "") or ""
        info.update({
            "width": w, "height": h, "rotation": rot,
            "display_width": eff_w, "display_height": eff_h,
            "pix_fmt": st.get("pix_fmt", ""),
            "color_range": st.get("color_range", ""),
            "color_transfer": trc,
            "is_hdr": trc in ("arib-std-b67", "smpte2084"),
            "orientation": "vertical" if eff_h > eff_w else ("horizontal" if eff_w > eff_h else "square"),
        })
    return info


def fast_frame(path, ts, out_jpg, tw=200, th=260):
    r = subprocess.run(
        [
            FFMPEG, "-y", "-v", "error", "-ss", f"{ts:.3f}", "-i", path,
            "-map", "0:v:0", "-frames:v", "1",
            "-vf", f"scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th}",
            out_jpg,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return r.returncode == 0 and os.path.exists(out_jpg)


def image_thumb(path, out_jpg, tw=200, th=260):
    r = subprocess.run(
        [
            FFMPEG, "-y", "-v", "error", "-i", path,
            "-frames:v", "1",
            "-vf", f"scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th}",
            out_jpg,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if r.returncode != 0 or not os.path.exists(out_jpg):
        # macOS HEIC fallback via sips
        if platform.system() == "Darwin" and shutil.which("sips"):
            subprocess.run(
                ["sips", "-s", "format", "jpeg", "-Z", str(max(tw, th)), path, "--out", out_jpg],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            # Cross-platform Pillow fallback (supports WebP/PNG/JPG + HEIC if pillow-heif installed)
            try:
                from PIL import Image, ImageOps
                try:
                    import pillow_heif
                    pillow_heif.register_heif_opener()
                except Exception:
                    pass
                im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
                im = ImageOps.fit(im, (tw, th), method=Image.Resampling.LANCZOS)
                im.save(out_jpg, quality=90)
            except Exception:
                pass
    return os.path.exists(out_jpg)


def stack_grid(tile_paths, cols, out_jpg):
    if not tile_paths:
        return
    rows = []
    for r in range(0, len(tile_paths), cols):
        chunk = tile_paths[r:r + cols]
        if len(chunk) < cols:
            chunk = chunk + [chunk[-1]] * (cols - len(chunk))
        rp = f"{out_jpg}.row{r}.jpg"
        cmd = [FFMPEG, "-y", "-v", "error"]
        for p in chunk:
            cmd += ["-i", p]
        cmd += ["-filter_complex", f"hstack=inputs={cols}", rp]
        subprocess.run(cmd, check=True)
        rows.append(rp)
    if len(rows) == 1:
        os.replace(rows[0], out_jpg)
    else:
        cmd = [FFMPEG, "-y", "-v", "error"]
        for rp in rows:
            cmd += ["-i", rp]
        cmd += ["-filter_complex", f"vstack=inputs={len(rows)}", out_jpg]
        subprocess.run(cmd, check=True)
        for rp in rows:
            if os.path.exists(rp):
                os.remove(rp)


def scout_directory(media_dir, out_dir, frames_per_video=3, rows_per_sheet=8):
    os.makedirs(out_dir, exist_ok=True)
    files = []
    for root, dirs, fnames in os.walk(media_dir):
        dirs.sort()
        # skip hidden or output dirs
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in sorted(fnames):
            if fn.startswith(".") or fn.startswith("成片_") or fn.startswith("output_"):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext in VIDEO_EXTS or ext in IMAGE_EXTS:
                files.append(os.path.join(root, fn))

    manifest = []
    row_imgs = []
    for idx, path in enumerate(files, 1):
        rel = os.path.relpath(path, media_dir)
        ext = os.path.splitext(path)[1].lower()
        is_img = ext in IMAGE_EXTS
        info = probe_media(path)
        info.update({"idx": idx, "rel": rel, "path": os.path.abspath(path), "type": "image" if is_img else "video"})

        row_jpg = os.path.join(out_dir, f"item_{idx:03d}.jpg")
        if is_img:
            tmp = os.path.join(out_dir, f"tmp_{idx:03d}.jpg")
            if image_thumb(path, tmp, 220, 220):
                subprocess.run([
                    FFMPEG, "-y", "-v", "error", "-i", tmp,
                    "-vf", f"pad={220 * frames_per_video}:220:(ow-iw)/2:0:black",
                    row_jpg,
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                os.remove(tmp)
        else:
            dur = max(0.2, info["duration"])
            fracs = [(k + 0.5) / frames_per_video for k in range(frames_per_video)]
            parts = []
            for k, fr in enumerate(fracs):
                tp = os.path.join(out_dir, f"tmp_{idx:03d}_{k}.jpg")
                if fast_frame(path, dur * fr, tp, 220, 220):
                    parts.append(tp)
            if parts:
                while len(parts) < frames_per_video:
                    parts.append(parts[-1])
                cmd = [FFMPEG, "-y", "-v", "error"]
                for p in parts:
                    cmd += ["-i", p]
                cmd += ["-filter_complex", f"hstack=inputs={frames_per_video}", row_jpg]
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for p in set(parts):
                    if os.path.exists(p):
                        os.remove(p)

        if os.path.exists(row_jpg):
            badge = f"#{idx:02d} IMG" if is_img else f"#{idx:02d} {info['duration']:.1f}s"
            _stamp_badge(row_jpg, badge)
            row_imgs.append((idx, row_jpg))
        manifest.append(info)
        hdr_tag = " [HDR]" if info["is_hdr"] else ""
        print(f"[{idx:02d}] {info['type'].upper():5s} | {info.get('display_width',0)}x{info.get('display_height',0)} | {info['duration']:5.2f}s{hdr_tag} | {rel}")

    sheets = []
    for i in range(0, len(row_imgs), rows_per_sheet):
        chunk = row_imgs[i:i + rows_per_sheet]
        sheet_path = os.path.join(out_dir, f"sheet_{i // rows_per_sheet + 1:02d}.jpg")
        if len(chunk) == 1:
            os.replace(chunk[0][1], sheet_path)
        else:
            cmd = [FFMPEG, "-y", "-v", "error"]
            for _, p in chunk:
                cmd += ["-i", p]
            cmd += ["-filter_complex", f"vstack=inputs={len(chunk)}", sheet_path]
            subprocess.run(cmd, check=True)
            for _, p in chunk:
                if os.path.exists(p):
                    os.remove(p)
        sheets.append({"sheet": sheet_path, "items": [idx for idx, _ in chunk]})

    manifest_path = os.path.join(out_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump({"media_dir": os.path.abspath(media_dir), "count": len(manifest), "sheets": sheets, "items": manifest}, f, ensure_ascii=False, indent=2)
    print(f"\nManifest saved: {manifest_path}")
    for s in sheets:
        print(f"Sheet: {s['sheet']} (items {s['items'][0]:02d}..{s['items'][-1]:02d})")


def scout_single_clip(clip_path, out_dir, count=10, start=0.0, end=None, cols=5):
    os.makedirs(out_dir, exist_ok=True)
    info = probe_media(clip_path)
    dur = info["duration"]
    t_end = min(dur - 0.05, end) if end is not None else max(0.1, dur - 0.05)
    t_start = max(0.0, min(start, t_end))
    times = [t_start + (t_end - t_start) * i / max(1, count - 1) for i in range(count)]
    base = os.path.splitext(os.path.basename(clip_path))[0]
    parts = []
    for k, ts in enumerate(times):
        tp = os.path.join(out_dir, f"_tmp_{base}_{k:02d}.jpg")
        if fast_frame(clip_path, ts, tp, 200, 260):
            _stamp_badge(tp, f"{ts:.2f}s")
            parts.append(tp)
    out_jpg = os.path.join(out_dir, f"scout_{base}.jpg")
    stack_grid(parts, min(cols, len(parts)), out_jpg)
    for p in parts:
        if os.path.exists(p):
            os.remove(p)
    print(json.dumps({
        "clip": os.path.abspath(clip_path),
        "duration": dur,
        "is_hdr": info["is_hdr"],
        "sheet": out_jpg,
        "timestamps": [round(t, 2) for t in times],
    }, ensure_ascii=False, indent=2))


def main():
    _setup_utf8()
    ap = argparse.ArgumentParser(description="Fast-seek footage scouter for wishcut-beat-4corner")
    ap.add_argument("media_dir", nargs="?", help="Directory containing user footage")
    ap.add_argument("--clip", help="Scout a single clip densely to pick exact peak timestamps")
    ap.add_argument("--out", required=True, help="Output directory for preview sheets and manifest.json")
    ap.add_argument("--count", type=int, default=10, help="Frame count for --clip mode")
    ap.add_argument("--start", type=float, default=0.0, help="Start time for --clip mode")
    ap.add_argument("--end", type=float, default=None, help="End time for --clip mode")
    ap.add_argument("--frames-per-video", type=int, default=3, help="Frames per video in directory scan mode")
    args = ap.parse_args()

    if args.clip:
        scout_single_clip(args.clip, args.out, count=args.count, start=args.start, end=args.end)
    elif args.media_dir:
        scout_directory(args.media_dir, args.out, frames_per_video=args.frames_per_video)
    else:
        ap.error("Provide either <media_dir> or --clip <path>")


if __name__ == "__main__":
    main()
