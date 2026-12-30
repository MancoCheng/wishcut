#!/usr/bin/env python3
"""
Cross-platform foreground subject cutout for wishcut-beat-4corner.
macOS 14+ uses Apple Vision; Windows/Linux falls back to rembg + Pillow.

Usage:
  python3 core/cutout.py <in.png> <out_fg_rgba.png> <out_mask.png> [--work-dir <dir>] [--erode 0.9]
  python3 core/cutout.py --scan <hero.mp4> --times 3.75,3.90,4.05,4.25,4.40 --out <dir> [--aspect 9:16]
"""

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SCRIPT_DIR)
SWIFT_SRC = os.path.join(SCRIPT_DIR, "swift", "cutout_vision.swift")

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


def _stamp_badge(img_path, label):
    """Stamp a crisp high-contrast corner label using Pillow (no FFmpeg drawtext needed)."""
    try:
        from PIL import Image, ImageDraw, ImageFont
        im = Image.open(img_path).convert("RGB")
        draw = ImageDraw.Draw(im)
        font_path = os.path.join(REPO_ROOT, "assets", "fonts", "Anton-Regular.ttf")
        try:
            font = ImageFont.truetype(font_path, 22) if os.path.exists(font_path) else ImageFont.load_default()
        except Exception:
            font = ImageFont.load_default()
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        pad_x, pad_y = 8, 4
        draw.rounded_rectangle(
            [8, 8, 8 + tw + pad_x * 2, 8 + th + pad_y * 2 + 2],
            radius=6,
            fill=(16, 20, 28),
        )
        draw.text((8 + pad_x - bbox[0], 8 + pad_y - bbox[1]), label, fill=(255, 220, 96), font=font)
        im.save(img_path, quality=92)
    except Exception:
        pass


def ensure_vision_binary(bin_dir):
    if platform.system() != "Darwin" or not shutil.which("swiftc"):
        return None
    try:
        major = int(platform.mac_ver()[0].split(".")[0])
        if major < 14:
            return None
    except Exception:
        return None
    os.makedirs(bin_dir, exist_ok=True)
    bin_path = os.path.join(bin_dir, "cutout_vision")
    if not os.path.exists(bin_path) or os.path.getmtime(SWIFT_SRC) > os.path.getmtime(bin_path):
        res = subprocess.run(
            ["swiftc", "-O", SWIFT_SRC, "-o", bin_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode != 0:
            print(f"[WARN] swiftc compile failed, trying rembg fallback:\n{res.stderr}", file=sys.stderr)
            return None
    return bin_path


def cutout_rembg(in_png, out_fg_png, out_mask_png, erode_px=1, body_shadow=0.36, foot_shadow=0.48):
    try:
        import numpy as np
        from PIL import Image, ImageEnhance, ImageFilter
        from rembg import remove
    except ImportError:
        print(
            "ERROR: Neither macOS Vision (macOS 14+ + swiftc) nor `rembg` is available.\n"
            "Windows / Linux users please install: pip install \"rembg[cpu]\" pillow numpy\n"
            "(or: pip install rembg onnxruntime pillow numpy)",
            file=sys.stderr,
        )
        sys.exit(1)

    orig = Image.open(in_png).convert("RGBA")
    try:
        cut = remove(orig)
    except Exception as e:
        print(
            f"ERROR: rembg cutout failed ({e}).\n"
            "Hint: On first run rembg downloads u2net.onnx (~176MB) from GitHub Releases.\n"
            "If network is slow/blocked, set a proxy or download u2net.onnx into ~/.u2net/ (or U2NET_HOME).",
            file=sys.stderr,
        )
        sys.exit(1)

    alpha = cut.split()[3]
    if erode_px >= 1:
        size = int(erode_px) * 2 + 1
        alpha = alpha.filter(ImageFilter.MinFilter(size=size))
    alpha = alpha.filter(ImageFilter.GaussianBlur(radius=0.5))
    alpha.save(out_mask_png)

    # Subtle foreground lift
    rgb = ImageEnhance.Brightness(orig.convert("RGB")).enhance(1.04)
    rgb = ImageEnhance.Contrast(rgb).enhance(1.05)
    rgb = ImageEnhance.Color(rgb).enhance(1.08)
    fg = rgb.convert("RGBA")
    fg.putalpha(alpha)

    # Soft 3D body drop shadow
    w, h = orig.size
    shadow_alpha = alpha.filter(ImageFilter.GaussianBlur(radius=14))
    shadow_alpha = shadow_alpha.point(lambda p: int(p * max(0.0, min(1.0, body_shadow))))
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    shadow.putalpha(shadow_alpha)

    # Grounding contact shadow when full body/shoes float above bottom edge (matches macOS Vision behavior)
    arr = np.asarray(alpha)
    ys, xs = np.nonzero(arr > 128)
    foot_y_ratio = 0.0
    if ys.size > 0:
        max_y = int(ys.max())
        foot_y_ratio = max_y / float(h)
        if foot_shadow > 0.01 and max_y < int(h * 0.94):
            foot_xs = xs[ys >= max_y - 40]
            if foot_xs.size > 0:
                fcx = float(foot_xs.mean())
                fcy = float(max_y - 6.0)
                span_x = max(80.0, float(foot_xs.max() - foot_xs.min()) * 0.95)
                r0 = span_x * 0.14
                r1 = span_x * 1.05
                yy, xx = np.ogrid[:h, :w]
                dx = xx - fcx
                dy = (yy - fcy) / 0.34
                dist = np.sqrt(dx * dx + dy * dy)
                t = np.clip((dist - r0) / max(1.0, r1 - r0), 0.0, 1.0)
                f_alpha = ((1.0 - t) * max(0.0, min(1.0, foot_shadow)) * 255.0).astype(np.uint8)
                foot_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                foot_layer.putalpha(Image.fromarray(f_alpha, mode="L"))
                shadow = Image.alpha_composite(foot_layer, shadow)

    composed = Image.alpha_composite(shadow, fg)
    composed.save(out_fg_png)
    print(f'{{"status":"ok","backend":"rembg","width":{w},"height":{h},"foot_y_ratio":{foot_y_ratio:.4f}}}')


def run_cutout(in_png, out_fg_png, out_mask_png, bin_dir, erode=0.9, body_shadow=0.36, foot_shadow=0.48, force_rembg=False):
    vbin = None if force_rembg else ensure_vision_binary(bin_dir)
    if vbin:
        res = subprocess.run(
            [vbin, in_png, out_fg_png, out_mask_png, str(erode), str(body_shadow), str(foot_shadow)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode == 0:
            print(res.stdout.strip())
            return "apple_vision"
        print(f"[WARN] Apple Vision failed ({res.stderr.strip()}), trying rembg fallback...", file=sys.stderr)
    cutout_rembg(
        in_png, out_fg_png, out_mask_png,
        erode_px=max(0, int(round(erode))),
        body_shadow=body_shadow,
        foot_shadow=foot_shadow,
    )
    return "rembg"


def scan_candidates(video_path, times, out_dir, aspect="9:16"):
    os.makedirs(out_dir, exist_ok=True)
    bin_dir = os.path.join(out_dir, ".bin")
    dims = {"9:16": (1080, 1920), "16:9": (1920, 1080), "3:4": (1080, 1440)}[aspect]
    w, h = dims
    previews = []
    for ts in times:
        tag = f"{ts:.2f}"
        raw_p = os.path.join(out_dir, f"frame_{tag}.png")
        fg_p = os.path.join(out_dir, f"fg_{tag}.png")
        mk_p = os.path.join(out_dir, f"mask_{tag}.png")
        pv_p = os.path.join(out_dir, f"prev_{tag}.jpg")
        subprocess.run([
            FFMPEG, "-y", "-v", "error", "-ss", tag, "-i", video_path,
            "-map", "0:v:0", "-frames:v", "1",
            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h}",
            raw_p,
        ], check=True)
        run_cutout(raw_p, fg_p, mk_p, bin_dir)
        # Overlay cutout over high-contrast slate blue so edges & missing fingers stand out clearly
        sw, sh = (360, 640) if h > w else (480, 270)
        subprocess.run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c=0x263248:s={w}x{h}",
            "-i", fg_p,
            "-filter_complex", f"[0:v][1:v]overlay=0:0,scale={sw}:{sh}",
            "-frames:v", "1", pv_p,
        ], check=True)
        _stamp_badge(pv_p, f"{tag}s")
        previews.append(pv_p)
    sheet = os.path.join(out_dir, "cutout_scan.jpg")
    if len(previews) == 1:
        shutil.copyfile(previews[0], sheet)
    else:
        cmd = [FFMPEG, "-y", "-v", "error"]
        for p in previews:
            cmd += ["-i", p]
        cmd += ["-filter_complex", f"hstack=inputs={len(previews)}", sheet]
        subprocess.run(cmd, check=True)
    print(f"Cutout candidate scan saved: {sheet} (times={times})")


def main():
    _setup_utf8()
    default_work = os.path.join(tempfile.gettempdir(), "wishcut_bin")
    ap = argparse.ArgumentParser(description="Cross-platform subject cutout for wishcut-beat-4corner")
    ap.add_argument("positional", nargs="*", help="<in.png> <out_fg.png> <out_mask.png>")
    ap.add_argument("--work-dir", default=default_work, help="Binary cache directory")
    ap.add_argument("--erode", type=float, default=0.9, help="Edge erosion radius in px")
    ap.add_argument("--body-shadow", type=float, default=0.36, help="3D body shadow opacity")
    ap.add_argument("--foot-shadow", type=float, default=0.48, help="Grounding contact shadow opacity")
    ap.add_argument("--force-rembg", action="store_true", help="Force rembg backend even on macOS")
    ap.add_argument("--scan", help="Video path to scan candidate cutout timestamps")
    ap.add_argument("--times", help="Comma-separated candidate timestamps for --scan")
    ap.add_argument("--out", help="Output directory for --scan")
    ap.add_argument("--aspect", default="9:16", choices=["9:16", "16:9", "3:4"])
    args = ap.parse_args()

    if args.scan:
        if not args.times or not args.out:
            ap.error("--scan requires --times and --out")
        tlist = [float(x.strip()) for x in args.times.split(",") if x.strip()]
        scan_candidates(args.scan, tlist, args.out, aspect=args.aspect)
    else:
        if len(args.positional) < 3:
            ap.error("Provide <in.png> <out_fg.png> <out_mask.png> or use --scan")
        run_cutout(
            args.positional[0], args.positional[1], args.positional[2],
            args.work_dir, erode=args.erode, body_shadow=args.body_shadow,
            foot_shadow=args.foot_shadow, force_rembg=args.force_rembg,
        )


if __name__ == "__main__":
    main()
