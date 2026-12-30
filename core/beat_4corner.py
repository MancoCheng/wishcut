#!/usr/bin/env python3
"""
4-corner 3D cutout beat-synced video renderer (wishcut-beat-4corner).

Usage:
  python3 core/beat_4corner.py <project.json> [--fast] [--no-cache] [--mute] [--no-swift]
"""

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SCRIPT_DIR)
SWIFT_DIR = os.path.join(SCRIPT_DIR, "swift")

if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
try:
    from env import find_tool
    FFMPEG = find_tool("ffmpeg")
    FFPROBE = find_tool("ffprobe")
except Exception:
    FFMPEG = "ffmpeg"
    FFPROBE = "ffprobe"

# Aspect presets: canvas (W, H) and corner box (BW, BH) leaving crisp editorial center cross gap
ASPECT_PRESETS = {
    "9:16": {"W": 1080, "H": 1920, "BW": 516, "BH": 918},
    "16:9": {"W": 1920, "H": 1080, "BW": 916, "BH": 516},
    "3:4":  {"W": 1080, "H": 1440, "BW": 516, "BH": 688},
}

COLOR_PRESETS = {
    "ccd_film": (
        "curves="
        "r='0/0.015 0.25/0.24 0.5/0.52 0.75/0.78 1/0.99':"
        "g='0/0.015 0.25/0.24 0.5/0.50 0.75/0.76 1/0.97':"
        "b='0/0.03 0.25/0.23 0.5/0.48 0.75/0.73 1/0.94',"
        "selectivecolor=correction_method=relative:"
        "blues='0.08 0.04 -0.18 0.22':"
        "cyans='0.10 -0.04 -0.14 0.16',"
        "eq=contrast=1.06:saturation=1.12:brightness=0.01,"
        "vignette=angle=PI/7"
    ),
    "clean": "eq=contrast=1.04:saturation=1.06,vignette=angle=PI/8",
    "warm_sunset": (
        "curves="
        "r='0/0.02 0.5/0.54 1/1':"
        "g='0/0.01 0.5/0.50 1/0.98':"
        "b='0/0.02 0.5/0.46 1/0.91',"
        "eq=contrast=1.06:saturation=1.14,vignette=angle=PI/7"
    ),
    "none": "null",
}

CLIP_GRADES = {
    "dehaze_mist": (
        "curves=all='0/0 0.14/0.09 0.50/0.49 0.85/0.87 1/1',"
        "eq=contrast=1.10:saturation=1.08,unsharp=5:5:0.45:3:3:0.0"
    ),
    "clean_coastal": (
        "colorbalance=rs=-0.04:gs=-0.02:bs=0.07:rh=-0.06:gh=-0.02:bh=0.09,"
        "curves=all='0/0 0.18/0.14 0.52/0.52 0.88/0.91 1/1',"
        "eq=contrast=1.09:saturation=1.16,unsharp=5:5:0.35:3:3:0.0"
    ),
    "dehaze_glass": (
        "curves=all='0/0 0.22/0.12 0.55/0.52 0.88/0.91 1/1',"
        "colorbalance=bs=0.05:bm=0.04,eq=contrast=1.16:saturation=1.15,unsharp=5:5:0.45:3:3:0.0"
    ),
    "crisp_snow": (
        "colorbalance=rs=-0.03:bm=0.06:bh=0.07,"
        "curves=all='0/0 0.20/0.14 0.55/0.56 0.86/0.90 1/1',"
        "eq=contrast=1.12:saturation=1.08,unsharp=5:5:0.40:3:3:0.0"
    ),
    "bright_clouds": (
        "colorbalance=rs=-0.03:bm=0.05:bh=0.06,"
        "curves=all='0/0 0.18/0.14 0.52/0.55 0.84/0.91 1/1',"
        "eq=contrast=1.11:saturation=1.14,unsharp=5:5:0.35:3:3:0.0"
    ),
}

NORM_COLOR = "setsar=1,scale=in_range=auto:out_range=tv,format=yuv420p"
HLG_TO_SDR = (
    "colorspace=all=bt709:iall=bt2020:itrc=bt2020-10:trc=bt709,"
    "eq=contrast=1.14:saturation=1.18:gamma=0.88:brightness=-0.02"
)


def _setup_utf8():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _stamp_badge(img_path, label):
    """Stamp a crisp slot label (e.g. TL1..BR4) on QC tiles via Pillow."""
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
        draw.text((6 + pad_x - bbox[0], 6 + pad_y - bbox[1]), label, fill=(255, 220, 96), font=font)
        im.save(img_path, quality=90)
    except Exception:
        pass


def run(cmd, desc=""):
    if desc:
        print(f"[STEP] {desc}", flush=True)
    res = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode != 0:
        print(f"ERROR in {desc}:\nCMD: {' '.join(cmd)}\nSTDERR:\n{res.stderr}", file=sys.stderr)
        sys.exit(1)
    return res


def probe_video(path):
    cmd = [
        FFPROBE, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "format=duration:stream=width,height,pix_fmt,color_transfer,avg_frame_rate,r_frame_rate:stream_side_data=rotation",
        "-of", "json", path,
    ]
    res = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode != 0 or not res.stdout.strip():
        return {"is_hdr": False, "duration": 0.0, "display_w": 0, "display_h": 0, "fps": 30.0}
    j = json.loads(res.stdout)
    dur = float(j.get("format", {}).get("duration", 0) or 0)
    st = (j.get("streams") or [{}])[0]
    w, h = int(st.get("width", 0) or 0), int(st.get("height", 0) or 0)
    rot = 0
    for sd in st.get("side_data_list", []):
        if "rotation" in sd:
            rot = int(round(float(sd["rotation"])))
    dw, dh = (h, w) if abs(rot) in (90, 270) else (w, h)
    trc = st.get("color_transfer", "") or ""
    fps = 30.0
    r_str = st.get("avg_frame_rate") or st.get("r_frame_rate") or "30/1"
    if "/" in r_str:
        num, den = r_str.split("/")
        if float(den) > 0:
            fps = float(num) / float(den)
    else:
        try:
            fps = float(r_str)
        except Exception:
            pass
    return {
        "is_hdr": trc in ("arib-std-b67", "smpte2084"),
        "duration": dur,
        "display_w": dw,
        "display_h": dh,
        "fps": fps,
    }


def compile_swift(name, bin_dir, no_swift=False):
    if no_swift or platform.system() != "Darwin" or not shutil.which("swiftc"):
        return None
    os.makedirs(bin_dir, exist_ok=True)
    src_p = os.path.join(SWIFT_DIR, f"{name}.swift")
    bin_p = os.path.join(bin_dir, name)
    if not os.path.exists(bin_p) or os.path.getmtime(src_p) > os.path.getmtime(bin_p):
        res = subprocess.run(
            ["swiftc", "-O", src_p, "-o", bin_p],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode != 0:
            print(f"[WARN] Failed to compile {name}.swift: {res.stderr}", file=sys.stderr)
            return None
    return bin_p


def resolve_path(p, base_dir):
    if not p:
        return p
    return p if os.path.isabs(p) else os.path.abspath(os.path.join(base_dir, p))


def build_speed_schedule(src_start, src_end, out_dur, fps, ramp_cfg, work_dir):
    """Build C2 smooth speed-ramp tables mapping output frames -> relative source time [0..span]."""
    span = max(0.05, src_end - src_start)
    n_out = max(1, int(round(out_dur * fps)))
    ramp_enabled = bool(ramp_cfg and ramp_cfg.get("enabled", False))
    boost = float(ramp_cfg.get("boost", 0.60)) if ramp_enabled else 0.0
    peak_u = float(ramp_cfg.get("peak_pos", 0.72)) if ramp_enabled else 0.7
    width_u = float(ramp_cfg.get("width", 0.27)) if ramp_enabled else 0.27

    M = 2000
    v_vals = [1.0 + boost * math.exp(-(((i / M) - peak_u) / max(0.05, width_u)) ** 2) for i in range(M + 1)]
    cum = [0.0]
    for i in range(M):
        cum.append(cum[-1] + 0.5 * (v_vals[i] + v_vals[i + 1]) / M)
    tot = cum[-1]

    schedule_pairs = []
    sched_path = os.path.join(work_dir, "intro_schedule.txt")
    with open(sched_path, "w", encoding="utf-8") as f:
        for k in range(n_out):
            u = k / max(1, n_out - 1)
            pos = u * M
            i0 = min(M - 1, int(pos))
            fr = pos - i0
            c = cum[i0] * (1.0 - fr) + cum[i0 + 1] * fr
            rel_t = span * (c / tot)
            ease = u * u * (3.0 - 2.0 * u)
            schedule_pairs.append((rel_t, ease))
            f.write(f"{rel_t:.6f} {ease:.6f}\n")

    inv_path = os.path.join(work_dir, "zoom_by_src.txt")
    with open(inv_path, "w", encoding="utf-8") as f:
        for j in range(501):
            rel_target = span * j / 500.0
            norm_c = min(1.0, max(0.0, rel_target / span)) * tot
            lo, hi = 0, M
            while lo < hi:
                mid = (lo + hi) // 2
                if cum[mid] < norm_c:
                    lo = mid + 1
                else:
                    hi = mid
            u = lo / M
            ease = u * u * (3.0 - 2.0 * u)
            f.write(f"{rel_target:.6f} {ease:.6f}\n")

    return sched_path, inv_path, schedule_pairs


def _render_hero_pillow(
    hpath, hinfo, src_start, span, W, H, FPS,
    zoom_start, zoom_end, c_start, c_end,
    schedule_pairs, opt_flow, needs_speed, intro_mp4, freeze_png, hcache,
):
    """Sub-pixel hero zoom + C2 speed-ramp renderer for Windows / Linux (Pillow + FFmpeg)."""
    from PIL import Image

    # Cap working decode dimensions so 4K footage stays fast and safe on 8GB laptops
    src_w = hinfo["display_w"] or W
    src_h = hinfo["display_h"] or H
    max_edge = max(W, H) * 1.5
    scale_f = min(1.0, max_edge / max(src_w, src_h))
    dec_w = max(2, int(round(src_w * scale_f)) // 2 * 2)
    dec_h = max(2, int(round(src_h * scale_f)) // 2 * 2)

    sample_fps = 120 if (opt_flow and needs_speed) else FPS
    hdr_f = f"{HLG_TO_SDR}," if hinfo["is_hdr"] else ""
    scale_vf = f"scale={dec_w}:{dec_h}:flags=lanczos"
    if opt_flow and needs_speed:
        pool_mp4 = os.path.join(hcache, "hero_pool_120fps.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-ss", f"{src_start:.4f}", "-t", f"{span + 0.20:.4f}", "-i", hpath,
            "-map", "0:v:0", "-an", "-dn", "-sn",
            "-vf", f"{hdr_f}{scale_vf},minterpolate=fps={sample_fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,format=yuv420p",
            "-c:v", "libx264", "-crf", "14", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            pool_mp4,
        ], "Optical-flow interpolate hero to 120fps (cross-platform)")
        dec_cmd = [
            FFMPEG, "-v", "error", "-i", pool_mp4,
            "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ]
    else:
        dec_cmd = [
            FFMPEG, "-v", "error",
            "-ss", f"{src_start:.4f}", "-t", f"{span + 0.20:.4f}", "-i", hpath,
            "-map", "0:v:0", "-an", "-dn", "-sn",
            "-vf", f"{hdr_f}{scale_vf},fps={sample_fps},format=rgb24",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ]

    enc_cmd = [
        FFMPEG, "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
        "-i", "pipe:0",
        "-c:v", "libx264", "-crf", "14", "-preset", "veryfast",
        "-pix_fmt", "yuv420p", "-color_range", "tv",
        intro_mp4,
    ]

    print(f"[STEP] Render cross-platform sub-pixel hero intro ({W}x{H} @{FPS}fps, {len(schedule_pairs)} frames)", flush=True)
    dec_p = subprocess.Popen(dec_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    enc_p = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)

    frame_bytes = dec_w * dec_h * 3
    target_ar = W / float(H)
    src_ar = dec_w / float(dec_h)
    if src_ar > target_ar:
        base_h = float(dec_h)
        base_w = base_h * target_ar
    else:
        base_w = float(dec_w)
        base_h = base_w / target_ar

    def read_exact(stream, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = stream.read(n - len(buf))
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf) if len(buf) == n else None

    cur_idx = -1
    cur_img = None
    last_out_img = None

    try:
        for rel_t, ease in schedule_pairs:
            want_idx = max(0, int(round(rel_t * sample_fps)))
            while cur_idx < want_idx:
                raw = read_exact(dec_p.stdout, frame_bytes)
                if raw is None:
                    break
                cur_img = Image.frombytes("RGB", (dec_w, dec_h), raw)
                cur_idx += 1
            if cur_img is None:
                raise RuntimeError("Failed to decode any video frames from hero clip")

            z = max(1.0, zoom_start + (zoom_end - zoom_start) * ease)
            cw = base_w / z
            ch = base_h / z
            cx_norm = c_start[0] + (c_end[0] - c_start[0]) * ease
            cy_norm = c_start[1] + (c_end[1] - c_start[1]) * ease

            cx = max(0.0, min(dec_w - cw, cx_norm * dec_w - cw * 0.5))
            cy_top = max(0.0, min(dec_h - ch, cy_norm * dec_h - ch * 0.5))

            out_img = cur_img.resize(
                (W, H),
                resample=Image.Resampling.BICUBIC,
                box=(cx, cy_top, cx + cw, cy_top + ch),
            )
            enc_p.stdin.write(out_img.tobytes())
            last_out_img = out_img
    finally:
        if enc_p.stdin:
            enc_p.stdin.close()
        if dec_p.stdout:
            dec_p.stdout.close()
        dec_err = dec_p.stderr.read().decode("utf-8", errors="replace") if dec_p.stderr else ""
        enc_err = enc_p.stderr.read().decode("utf-8", errors="replace") if enc_p.stderr else ""
        dec_p.wait()
        enc_rc = enc_p.wait()
        if enc_rc != 0:
            print(f"ERROR encoding cross-platform hero intro:\nDEC: {dec_err}\nENC: {enc_err}", file=sys.stderr)
            sys.exit(1)

    if last_out_img is not None:
        last_out_img.save(freeze_png)


def _apply_finale_zoom_pillow(comp_mp4, out_mp4, W, H, FPS, z_start, total_dur, max_zoom, work_dir):
    """Cross-platform sub-pixel slow finale push-in (only re-processes the last ~0.5-1.5s tail)."""
    from PIL import Image

    tail_dur = max(0.05, total_dur - z_start)
    prefix_mp4 = os.path.join(work_dir, "_finale_prefix.mp4")
    tail_zoomed_mp4 = os.path.join(work_dir, "_finale_tail.mp4")

    run([
        FFMPEG, "-y", "-v", "error", "-i", comp_mp4,
        "-vf", f"trim=end={z_start:.4f},setpts=PTS-STARTPTS",
        "-c:v", "libx264", "-crf", "14", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-color_range", "tv",
        prefix_mp4,
    ], "Slice pre-finale segment")

    dec_cmd = [
        FFMPEG, "-v", "error", "-i", comp_mp4,
        "-vf", f"trim=start={z_start:.4f},setpts=PTS-STARTPTS,format=rgb24",
        "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
    ]
    enc_cmd = [
        FFMPEG, "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
        "-i", "pipe:0",
        "-c:v", "libx264", "-crf", "14", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-color_range", "tv",
        tail_zoomed_mp4,
    ]
    print("[STEP] Apply cross-platform sub-pixel finale push-in", flush=True)
    dec_p = subprocess.Popen(dec_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    enc_p = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    frame_bytes = W * H * 3
    idx = 0
    try:
        while True:
            buf = bytearray()
            while len(buf) < frame_bytes:
                chunk = dec_p.stdout.read(frame_bytes - len(buf))
                if not chunk:
                    break
                buf.extend(chunk)
            if len(buf) < frame_bytes:
                break
            t_rel = idx / float(FPS)
            u = min(1.0, t_rel / max(0.01, tail_dur))
            ease = 1.0 - (1.0 - u) * (1.0 - u)
            z = 1.0 + (max_zoom - 1.0) * ease
            cw = W / z
            ch = H / z
            x0 = (W - cw) * 0.5
            y0 = (H - ch) * 0.5
            im = Image.frombytes("RGB", (W, H), bytes(buf))
            out_im = im.resize((W, H), resample=Image.Resampling.BICUBIC, box=(x0, y0, x0 + cw, y0 + ch))
            enc_p.stdin.write(out_im.tobytes())
            idx += 1
    finally:
        if enc_p.stdin:
            enc_p.stdin.close()
        if dec_p.stdout:
            dec_p.stdout.close()
        dec_p.wait()
        if enc_p.wait() != 0:
            sys.exit("ERROR in cross-platform finale zoom")

    run([
        FFMPEG, "-y", "-v", "error",
        "-i", prefix_mp4, "-i", tail_zoomed_mp4,
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,format=yuv420p[v]",
        "-map", "[v]", "-r", str(FPS),
        "-c:v", "libx264", "-crf", "14", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-color_range", "tv",
        out_mp4,
    ], "Join finale zoomed master")


def render_hero_pipeline(
    cfg, W, H, FPS, t_freeze, work_dir, bin_dir, base_dir,
    fast_mode=False, no_cache=False, no_swift=False,
):
    hero = cfg["hero"]
    hpath = resolve_path(hero["path"], base_dir)
    assert os.path.exists(hpath), f"Hero video not found: {hpath}"
    hinfo = probe_video(hpath)

    src_start = float(hero.get("src_start", 0.0))
    src_end = float(hero.get("src_end", min(hinfo["duration"] - 0.05, src_start + t_freeze)))
    zoom_start = float(hero.get("zoom_start", 1.0))
    zoom_end = float(hero.get("zoom_end", 1.0))
    c_start = hero.get("center_start", [0.5, 0.5])
    c_end = hero.get("center_end", [0.5, 0.5])
    ramp_cfg = hero.get("speed_ramp", {"enabled": False})
    opt_flow = bool(hero.get("optical_flow", True)) and not fast_mode
    cut_cfg = hero.get("cutout", {})
    erode = float(cut_cfg.get("erode", 0.9))
    body_shadow = float(cut_cfg.get("body_shadow", 0.36))
    foot_shadow = float(cut_cfg.get("foot_shadow", 0.48))

    # Hash hero params to reuse cached optical-flow intro & cutout across wish-iterations!
    cache_key_obj = {
        "engine_v": 2,
        "path": hpath, "mtime": os.path.getmtime(hpath),
        "W": W, "H": H, "FPS": FPS, "t_freeze": round(t_freeze, 4),
        "src_start": src_start, "src_end": src_end,
        "zoom_start": zoom_start, "zoom_end": zoom_end,
        "c_start": c_start, "c_end": c_end,
        "ramp_cfg": ramp_cfg, "opt_flow": opt_flow, "no_swift": no_swift,
        "erode": erode, "body_shadow": body_shadow, "foot_shadow": foot_shadow,
    }
    hhash = hashlib.sha256(json.dumps(cache_key_obj, sort_keys=True).encode()).hexdigest()[:14]
    hcache = os.path.join(work_dir, f"hero_cache_{hhash}")
    intro_mp4 = os.path.join(hcache, "intro.mp4")
    freeze_png = os.path.join(hcache, "freeze_frame.png")
    fg_rgba = os.path.join(hcache, "fg_3d_rgba.png")

    if not no_cache and all(os.path.exists(p) for p in (intro_mp4, freeze_png, fg_rgba)):
        print(f"[CACHE HIT] Reusing hero intro & cutout ({hhash})")
        return intro_mp4, freeze_png, fg_rgba

    os.makedirs(hcache, exist_ok=True)
    sched_path, inv_path, schedule_pairs = build_speed_schedule(src_start, src_end, t_freeze, FPS, ramp_cfg, hcache)

    zoom_bin = compile_swift("zoom_intro", bin_dir, no_swift=no_swift)
    ramp_bin = compile_swift("sample_ramp", bin_dir, no_swift=no_swift)
    span = max(0.05, src_end - src_start)
    needs_speed = abs(span - t_freeze) > 0.03 or bool(ramp_cfg and ramp_cfg.get("enabled"))

    if zoom_bin and ramp_bin:
        # macOS Metal GPU sub-pixel zoom path; pre-normalize 10-bit HDR hero to BT.709 SDR first
        swift_in = hpath
        swift_start, swift_end = src_start, src_end
        if hinfo["is_hdr"]:
            hero_sdr = os.path.join(hcache, "hero_sdr.mp4")
            run([
                FFMPEG, "-y", "-v", "error",
                "-ss", f"{src_start:.4f}", "-t", f"{span + 0.25:.4f}", "-i", hpath,
                "-map", "0:v:0", "-an", "-dn", "-sn",
                "-vf", f"{HLG_TO_SDR},{NORM_COLOR}",
                "-c:v", "libx264", "-crf", "13", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                hero_sdr,
            ], "Normalize 10-bit HDR hero clip to BT.709 SDR")
            swift_in = hero_sdr
            swift_start, swift_end = 0.0, span

        zoomed_src = os.path.join(hcache, "zoomed_src.mp4")
        run([
            zoom_bin, swift_in, inv_path, zoomed_src, freeze_png,
            str(W), str(H), str(FPS),
            f"{swift_start:.4f}", f"{swift_end:.4f}",
            f"{zoom_start:.4f}", f"{zoom_end:.4f}",
            f"{c_start[0]:.4f}", f"{c_start[1]:.4f}",
            f"{c_end[0]:.4f}", f"{c_end[1]:.4f}",
        ], "Render Metal GPU sub-pixel hero zoom prepass")

        if needs_speed:
            if opt_flow:
                interp_mp4 = os.path.join(hcache, "zoomed_180fps.mp4")
                run([
                    FFMPEG, "-y", "-v", "error", "-i", zoomed_src,
                    "-vf", "minterpolate=fps=180:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1",
                    "-c:v", "libx264", "-crf", "14", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                    interp_mp4,
                ], "Optical-flow interpolate hero to 180fps")
                run([ramp_bin, interp_mp4, sched_path, intro_mp4, str(W), str(H), "180", str(FPS)], "Sample smooth speed-ramped hero intro")
            else:
                run([ramp_bin, zoomed_src, sched_path, intro_mp4, str(W), str(H), str(FPS), str(FPS)], "Sample fast speed-ramped hero intro")
        else:
            # Normalize CFR FPS cleanly even when hero source is 24/30fps or VFR
            run([
                FFMPEG, "-y", "-v", "error", "-i", zoomed_src,
                "-vf", f"fps={FPS},trim=duration={t_freeze:.4f},setpts=PTS-STARTPTS,{NORM_COLOR}",
                "-c:v", "libx264", "-crf", "14", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                intro_mp4,
            ], "Normalize hero intro frame rate to exact freeze timestamp")
    else:
        # Cross-platform Windows / Linux path (sub-pixel Pillow + FFmpeg)
        try:
            import PIL  # noqa: F401
            _render_hero_pillow(
                hpath, hinfo, src_start, span, W, H, FPS,
                zoom_start, zoom_end, c_start, c_end,
                schedule_pairs, opt_flow, needs_speed, intro_mp4, freeze_png, hcache,
            )
        except ImportError:
            # Minimal FFmpeg fallback if Pillow is absent
            speed_ratio = t_freeze / span
            hdr_f = f"{HLG_TO_SDR}," if hinfo["is_hdr"] else ""
            n_src_f = max(1, int(round(span * FPS)))
            vf_parts = [
                f"fps={FPS}",
                f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos",
                f"crop={W}:{H}:(iw-{W})*{c_end[0]:.3f}:(ih-{H})*{c_end[1]:.3f}",
            ]
            if zoom_end > 1.01:
                vf_parts.append(
                    f"zoompan=z='{zoom_start:.3f}+({zoom_end - zoom_start:.3f})*min(1,on/{n_src_f})'"
                    f":x='iw*{c_end[0]:.3f}-(iw/zoom/2)':y='ih*{c_end[1]:.3f}-(ih/zoom/2)':d=1:s={W}x{H}:fps={FPS}"
                )
            vf = f"{hdr_f}{','.join(vf_parts)},setpts={speed_ratio:.6f}*(PTS-STARTPTS),fps={FPS},trim=duration={t_freeze:.4f},setpts=PTS-STARTPTS,{NORM_COLOR}"
            run([
                FFMPEG, "-y", "-v", "error",
                "-ss", f"{src_start:.3f}", "-t", f"{span + 0.15:.3f}", "-i", hpath,
                "-map", "0:v:0", "-an", "-dn", "-sn",
                "-vf", vf, "-c:v", "libx264", "-crf", "14", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                intro_mp4,
            ], "Render minimal FFmpeg hero intro")
            run([
                FFMPEG, "-y", "-v", "error", "-sseof", "-0.04", "-i", intro_mp4,
                "-frames:v", "1", freeze_png,
            ], "Extract hero freeze frame")

    # Run cross-platform foreground cutout (Apple Vision on macOS 14+ / rembg fallback on Windows/Linux)
    mask_png = os.path.join(hcache, "cutout_mask.png")
    cut_cmd = [
        sys.executable, os.path.join(SCRIPT_DIR, "cutout.py"),
        freeze_png, fg_rgba, mask_png,
        "--work-dir", bin_dir,
        "--erode", str(erode),
        "--body-shadow", str(body_shadow),
        "--foot-shadow", str(foot_shadow),
    ]
    run(cut_cmd, "Generate 3D foreground subject cutout + shadows")

    return intro_mp4, freeze_png, fg_rgba


def make_crop_filter(mode, BW, BH, is_hdr, is_portrait_src, crop_x=None, crop_y=None, zoom=1.0, apply_norm=True):
    hdr_prefix = f"{HLG_TO_SDR}," if is_hdr else ""
    tail = f",{hdr_prefix}{NORM_COLOR}" if apply_norm else (f",{HLG_TO_SDR}" if is_hdr else "")
    z = max(1.0, float(zoom or 1.0))
    if crop_x is not None or crop_y is not None or z > 1.001:
        ax = 0.5 if crop_x is None else max(0.0, min(1.0, float(crop_x)))
        ay = 0.5 if crop_y is None else max(0.0, min(1.0, float(crop_y)))
        sw = int(round(BW * z))
        sh = int(round(BH * z))
        return (
            f"scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={BW}:{BH}:(iw-{BW})*{ax:.4f}:(ih-{BH})*{ay:.4f}{tail}"
        )
    if mode == "auto":
        # Auto portrait protection when putting vertical footage into landscape boxes:
        # 0.38 anchor keeps head & eyes framed cleanly instead of slicing chin or forehead!
        mode = "upper_mid" if (is_portrait_src and BW > BH) else "center"

    if mode == "zoom108":
        return (
            f"crop=iw*0.92:ih*0.90:(iw*0.04):(ih*0.03),"
            f"scale={BW}:{BH}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={BW}:{BH}:(iw-{BW})/2:(ih-{BH})/2{tail}"
        )
    if mode == "lift_face":
        sw, sh = int(round(BW * 1.12)), int(round(BH * 1.12))
        return (
            f"scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={BW}:{BH}:(iw-{BW})/2:(ih-{BH})*0.90{tail}"
        )
    if mode == "trim_bottom":
        return (
            f"crop=iw:ih*0.72:0:0,"
            f"scale={BW}:{BH}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={BW}:{BH}:(iw-{BW})/2:(ih-{BH})/2{tail}"
        )
    base = f"scale={BW}:{BH}:force_original_aspect_ratio=increase:flags=lanczos"
    if mode == "top":
        return f"{base},crop={BW}:{BH}:(iw-{BW})/2:(ih-{BH})*0.22{tail}"
    if mode == "upper_mid":
        return f"{base},crop={BW}:{BH}:(iw-{BW})/2:(ih-{BH})*0.38{tail}"
    if mode == "bottom":
        return f"{base},crop={BW}:{BH}:(iw-{BW})/2:(ih-{BH})*0.80{tail}"
    if mode == "right":
        return f"{base},crop={BW}:{BH}:(iw-{BW})*0.85:(ih-{BH})/2{tail}"
    if mode == "left":
        return f"{base},crop={BW}:{BH}:(iw-{BW})*0.15:(ih-{BH})/2{tail}"
    return f"{base},crop={BW}:{BH}:(iw-{BW})/2:(ih-{BH})/2{tail}"


def _prepare_image_source(fpath, tmp_jpg):
    """Ensure HEIC / EXIF-rotated photos decode cleanly on macOS, Windows, and Linux."""
    ext = os.path.splitext(fpath)[1].lower()
    if ext == ".heic":
        if platform.system() == "Darwin" and shutil.which("sips"):
            res = subprocess.run(
                ["sips", "-s", "format", "jpeg", fpath, "--out", tmp_jpg],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if res.returncode == 0 and os.path.exists(tmp_jpg):
                return tmp_jpg
        try:
            from PIL import Image, ImageOps
            try:
                import pillow_heif
                pillow_heif.register_heif_opener()
            except Exception:
                pass
            im = ImageOps.exif_transpose(Image.open(fpath)).convert("RGB")
            im.save(tmp_jpg, quality=95)
            return tmp_jpg
        except Exception:
            pass
    return fpath


def main():
    _setup_utf8()
    ap = argparse.ArgumentParser(description="Render universal beat-synced 4-corner 3D cutout travel video")
    ap.add_argument("project_json", help="Path to project.json")
    ap.add_argument("--fast", action="store_true", help="Skip optical flow for rapid preview (~15s)")
    ap.add_argument("--no-cache", action="store_true", help="Force re-render hero cache")
    ap.add_argument("--mute", action="store_true", help="Output silent video (for direct Douyin original sound mounting)")
    ap.add_argument("--no-swift", action="store_true", help="Force cross-platform Python/Pillow path (useful for testing Windows/Linux behavior on macOS)")
    args = ap.parse_args()

    proj_path = os.path.abspath(args.project_json)
    base_dir = os.path.dirname(proj_path)
    with open(proj_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    aspect = cfg.get("aspect", "9:16")
    if aspect not in ASPECT_PRESETS:
        sys.exit(f"Unsupported aspect '{aspect}'. Use one of: {list(ASPECT_PRESETS.keys())}")
    preset = ASPECT_PRESETS[aspect]
    W, H, BW, BH = preset["W"], preset["H"], preset["BW"], preset["BH"]
    FPS = int(cfg.get("fps", 60))

    work_dir = resolve_path(cfg.get("work_dir", ".wishcut_work"), base_dir)
    out_path = resolve_path(cfg["output"], base_dir)
    os.makedirs(work_dir, exist_ok=True)
    out_dir = os.path.dirname(out_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    bin_dir = os.path.join(work_dir, ".bin")
    clips_dir = os.path.join(work_dir, f"clips_{aspect.replace(':', 'x')}")
    os.makedirs(clips_dir, exist_ok=True)

    # Beat timing
    timing = cfg["timing"]
    t_freeze = float(timing["freeze_time"])
    total_dur = float(timing["total_duration"])
    bpm = float(timing.get("bpm", 142.86))
    beat_step = float(timing.get("beat_step", 60.0 / bpm))

    corners_cfg = cfg["corners"]
    per_corner = len(corners_cfg["TL"])
    assert per_corner in (1, 2, 4), "Each corner must have 1, 2, or 4 clips (4, 8, or 16 total)"
    for c in ("TL", "TR", "BL", "BR"):
        assert len(corners_cfg[c]) == per_corner, f"Corner {c} clip count mismatch"

    total_slots = per_corner * 4
    slot_step = beat_step * (16 // total_slots)
    slots = timing.get("slots") or [t_freeze + i * slot_step for i in range(total_slots)]

    corner_pos = {
        "TL": (0, 0),
        "TR": (W - BW, 0),
        "BL": (0, H - BH),
        "BR": (W - BW, H - BH),
    }
    corner_starts = {
        "TL": slots[0],
        "TR": slots[per_corner],
        "BL": slots[2 * per_corner],
        "BR": slots[3 * per_corner],
    }

    # 1. Hero intro + freeze + 3D cutout (cached!)
    intro_mp4, freeze_png, fg_rgba = render_hero_pipeline(
        cfg, W, H, FPS, t_freeze, work_dir, bin_dir, base_dir,
        fast_mode=args.fast, no_cache=args.no_cache, no_swift=args.no_swift,
    )

    # 2. Render all 4 corner tracks with beat punch-in pop + HDR auto-normalization
    effects = cfg.get("effects", {})
    beat_pop = bool(effects.get("beat_pop", True))
    pop_scale = float(effects.get("beat_pop_scale", 0.065))
    pop_frames = int(effects.get("beat_pop_frames", 5))
    freeze_last_slot = bool(effects.get("freeze_last_slot", True))
    pop_vf = (
        f",zoompan=z='if(lte(on,{pop_frames}),1.0+{pop_scale:.4f}*pow(1-on/{pop_frames},2),1.0)'"
        f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={BW}x{BH}:fps={FPS}"
        if beat_pop else ""
    )

    corner_videos = {}
    slot_labels = []
    for c_i, cname in enumerate(("TL", "TR", "BL", "BR")):
        seg_files = []
        for idx, item in enumerate(corners_cfg[cname]):
            slot_labels.append(f"{cname}{idx + 1}")
            fpath = resolve_path(item["path"], base_dir)
            assert os.path.exists(fpath), f"Corner clip not found: {fpath}"
            ext = os.path.splitext(fpath)[1].lower()
            is_img = item.get("type") == "image" or ext in (".jpg", ".jpeg", ".png", ".heic", ".webp")
            ss = float(item.get("ss", 0.0))
            cmode = item.get("crop", "auto")

            s_idx = c_i * per_corner + idx
            is_last = (idx == per_corner - 1)
            t0 = slots[s_idx]
            if s_idx < total_slots - 1:
                t1 = slots[s_idx + 1]
            else:
                # If user extended total_duration for a finale hold (> 1.35x beat), freeze BR last slot cleanly too
                if freeze_last_slot and (total_dur - t0) > slot_step * 1.35:
                    t1 = t0 + slot_step
                else:
                    t1 = total_dur
            seg_dur = max(0.1, t1 - t0)
            freeze_tail = (total_dur - t1 + 0.20) if is_last else 0.0
            seg_out = os.path.join(clips_dir, f"{cname}_{idx + 1}.mp4")

            clip_grade = item.get("grade")
            grade_f = ""
            if clip_grade:
                gf = CLIP_GRADES.get(clip_grade, clip_grade)
                grade_f = f",{gf}"

            if is_img:
                n_move = max(1, int(round(seg_dur * FPS)))
                n_freeze = max(0, int(round(freeze_tail * FPS)))
                img_in = _prepare_image_source(fpath, os.path.join(clips_dir, f"{cname}_{idx + 1}_conv.jpg"))
                vinfo = probe_video(img_in)
                is_portrait = vinfo["display_h"] > vinfo["display_w"]
                prep_img = os.path.join(clips_dir, f"{cname}_{idx + 1}_src.png")
                img_mode = "top" if (cmode == "auto" and item.get("crop_y") is None) else cmode
                img_cf = make_crop_filter(
                    img_mode, BW * 2, BH * 2, False, is_portrait,
                    crop_x=item.get("crop_x"), crop_y=item.get("crop_y"), zoom=item.get("zoom", 1.0),
                    apply_norm=False,
                )
                run([
                    FFMPEG, "-y", "-v", "error", "-i", img_in,
                    "-vf", f"{img_cf}{grade_f}",
                    "-frames:v", "1", prep_img,
                ], f"Prep photo {cname}_{idx + 1}")
                if beat_pop:
                    z_expr = (
                        f"if(lte(on,{pop_frames}),1.01+{pop_scale:.4f}*pow(1-on/{pop_frames},2),"
                        f"if(lt(on,{n_move}),1.01+0.03*(on-{pop_frames})/{max(1, n_move - pop_frames)},1.04))"
                    )
                else:
                    z_expr = f"if(lt(on,{n_move}),1.0+0.05*on/{n_move},1.05)"
                vf = f"zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={n_move + n_freeze}:s={BW}x{BH}:fps={FPS},{NORM_COLOR}"
                run([
                    FFMPEG, "-y", "-v", "error", "-i", prep_img,
                    "-map", "0:v:0", "-an", "-dn", "-sn",
                    "-vf", vf, "-c:v", "libx264", "-crf", "14", "-preset", "veryfast",
                    "-pix_fmt", "yuv420p", "-color_range", "tv", seg_out,
                ], f"Render photo {cname}_{idx + 1}")
            else:
                vinfo = probe_video(fpath)
                is_portrait = vinfo["display_h"] > vinfo["display_w"]
                cf = make_crop_filter(
                    cmode, BW, BH, vinfo["is_hdr"], is_portrait,
                    crop_x=item.get("crop_x"), crop_y=item.get("crop_y"), zoom=item.get("zoom", 1.0),
                )
                # Pad slightly before trim so short clips never pull subsequent beats off-rhythm
                vf = f"{cf}{grade_f},fps={FPS},tpad=stop_mode=clone:stop_duration={seg_dur:.4f},trim=duration={seg_dur:.4f},setpts=PTS-STARTPTS{pop_vf}"
                if freeze_tail > 0.001:
                    vf += f",tpad=stop_mode=clone:stop_duration={freeze_tail:.4f}"
                vf += f",{NORM_COLOR}"
                run([
                    FFMPEG, "-y", "-v", "error",
                    "-ss", f"{ss:.3f}", "-t", f"{seg_dur + 0.6:.4f}", "-i", fpath,
                    "-map", "0:v:0", "-an", "-dn", "-sn",
                    "-vf", vf, "-c:v", "libx264", "-crf", "14", "-preset", "veryfast",
                    "-pix_fmt", "yuv420p", "-color_range", "tv", seg_out,
                ], f"Render clip {cname}_{idx + 1} ({os.path.basename(fpath)} @{ss:.2f}s{' [HDR]' if vinfo['is_hdr'] else ''})")
            seg_files.append(seg_out)

        track_out = os.path.join(clips_dir, f"track_{cname}.mp4")
        if len(seg_files) == 1:
            shutil.copyfile(seg_files[0], track_out)
        else:
            in_args = sum([["-i", sf] for sf in seg_files], [])
            v_ins = "".join(f"[{k}:v]" for k in range(len(seg_files)))
            run(
                [FFMPEG, "-y", "-v", "error"] + in_args + [
                    "-filter_complex", f"{v_ins}concat=n={len(seg_files)}:v=1:a=0,format=yuv420p[v]",
                    "-map", "[v]", "-r", str(FPS),
                    "-c:v", "libx264", "-crf", "14", "-preset", "veryfast",
                    "-pix_fmt", "yuv420p", "-color_range", "tv", track_out,
                ],
                f"Concat corner track {cname}",
            )
        corner_videos[cname] = track_out

    # 3. Master composite + unified color grade
    color_name = cfg.get("color_grade", "ccd_film")
    grade_vf = COLOR_PRESETS.get(color_name, COLOR_PRESETS["ccd_film"])
    bg_dim = "eq=brightness=-0.08:contrast=0.94:saturation=0.92"

    fc = (
        f"[0:v]fps={FPS},setpts=PTS-STARTPTS,format=yuv420p[intro_v];"
        f"[1:v]loop=loop=-1:size=1:start=0,fps={FPS},trim=duration={total_dur - t_freeze + 0.3:.4f},setpts=PTS-STARTPTS,{bg_dim},format=yuv420p[bg_freeze];"
        f"[intro_v][bg_freeze]concat=n=2:v=1:a=0[base];"
        f"[2:v]fps={FPS},setpts=PTS-STARTPTS+{corner_starts['TL']:.4f}/TB[tl];"
        f"[3:v]fps={FPS},setpts=PTS-STARTPTS+{corner_starts['TR']:.4f}/TB[tr];"
        f"[4:v]fps={FPS},setpts=PTS-STARTPTS+{corner_starts['BL']:.4f}/TB[bl];"
        f"[5:v]fps={FPS},setpts=PTS-STARTPTS+{corner_starts['BR']:.4f}/TB[br];"
        f"[6:v]format=rgba[fg];"
        f"[base][tl]overlay=x={corner_pos['TL'][0]}:y={corner_pos['TL'][1]}:enable='gte(t,{corner_starts['TL']:.4f})':eof_action=repeat[c1];"
        f"[c1][tr]overlay=x={corner_pos['TR'][0]}:y={corner_pos['TR'][1]}:enable='gte(t,{corner_starts['TR']:.4f})':eof_action=repeat[c2];"
        f"[c2][bl]overlay=x={corner_pos['BL'][0]}:y={corner_pos['BL'][1]}:enable='gte(t,{corner_starts['BL']:.4f})':eof_action=repeat[c3];"
        f"[c3][br]overlay=x={corner_pos['BR'][0]}:y={corner_pos['BR'][1]}:enable='gte(t,{corner_starts['BR']:.4f})':eof_action=repeat[c4];"
        f"[c4][fg]overlay=x=0:y=0:enable='gte(t,{t_freeze:.4f})'[comp];"
        f"[comp]{grade_vf},format=yuv420p[vout]"
    )

    comp_mp4 = os.path.join(work_dir, "master_comp_noaudio.mp4")
    run([
        FFMPEG, "-y", "-v", "error",
        "-i", intro_mp4, "-i", freeze_png,
        "-i", corner_videos["TL"], "-i", corner_videos["TR"],
        "-i", corner_videos["BL"], "-i", corner_videos["BR"],
        "-i", fg_rgba,
        "-filter_complex", fc,
        "-map", "[vout]", "-t", f"{total_dur:.4f}", "-r", str(FPS),
        "-c:v", "libx264", "-crf", "14", "-preset", "veryfast",
        "-pix_fmt", "yuv420p", "-color_range", "tv", comp_mp4,
    ], f"Composite {W}x{H} graded master ({total_dur:.2f}s)")

    # Optional subtle sub-pixel finale push-in (macOS Metal GPU or cross-platform Pillow)
    video_ready = comp_mp4
    finale_zoom = float(effects.get("finale_zoom", 1.0))
    if finale_zoom > 1.002:
        z_start = float(effects.get("finale_zoom_start", max(t_freeze, total_dur - 1.5)))
        fbin = compile_swift("finale_zoom", bin_dir, no_swift=args.no_swift)
        if fbin:
            video_ready = os.path.join(work_dir, "master_zoomed.mp4")
            run([
                fbin, comp_mp4, video_ready,
                str(W), str(H), str(FPS),
                f"{z_start:.3f}", f"{total_dur:.3f}", f"{finale_zoom:.4f}",
            ], "Apply GPU subtle finale push-in")
        else:
            try:
                import PIL  # noqa: F401
                video_ready = os.path.join(work_dir, "master_zoomed.mp4")
                _apply_finale_zoom_pillow(comp_mp4, video_ready, W, H, FPS, z_start, total_dur, finale_zoom, work_dir)
            except ImportError:
                print("[INFO] Pillow not installed; skipping finale_zoom", flush=True)

    # 4. Final mux (with optional clean audio EQ + smooth cosine fade-out, or --mute)
    audio_cfg = cfg.get("audio") or {}
    audio_path = resolve_path(audio_cfg.get("path", ""), base_dir)
    mute = args.mute or bool(audio_cfg.get("mute", False)) or not audio_path

    if mute:
        run([
            FFMPEG, "-y", "-v", "error", "-i", video_ready,
            "-map", "0:v:0", "-an", "-t", f"{total_dur:.4f}",
            "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-profile:v", "high",
            "-pix_fmt", "yuv420p", "-color_range", "tv", "-movflags", "+faststart",
            out_path,
        ], "Export muted master MP4 (for Douyin original sound mounting)")
    else:
        assert os.path.exists(audio_path), f"Audio file not found: {audio_path}"
        a_start = float(audio_cfg.get("start", 0.0))
        fade_out = float(audio_cfg.get("fade_out", 0.25))
        fo_st = max(0.0, total_dur - fade_out)
        eq_str = "equalizer=f=70:width_type=o:width=1.2:g=1.8,equalizer=f=9500:width_type=o:width=1.5:g=1.0,alimiter=limit=0.95," if audio_cfg.get("master_eq", True) else ""
        af = f"{eq_str}afade=t=in:st=0:d=0.015:curve=hsin,afade=t=out:st={fo_st:.3f}:d={fade_out:.3f}:curve=hsin"
        run([
            FFMPEG, "-y", "-v", "error",
            "-i", video_ready,
            "-ss", f"{a_start:.3f}", "-i", audio_path,
            "-map", "0:v:0", "-map", "1:a:0",
            "-t", f"{total_dur:.4f}",
            "-af", af,
            "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-profile:v", "high",
            "-pix_fmt", "yuv420p", "-color_range", "tv",
            "-c:a", "aac", "-b:a", "256k",
            "-movflags", "+faststart",
            out_path,
        ], "Mux final H.264 + mastered AAC MP4")

    # 5. Auto-generate labeled visual QC sheet (every beat + final frame) so AI Director can verify!
    qc_dir = os.path.join(work_dir, "qc")
    os.makedirs(qc_dir, exist_ok=True)
    qc_final = os.path.join(qc_dir, "qc_final.png")
    run([
        FFMPEG, "-y", "-v", "error", "-ss", f"{max(0.0, total_dur - 0.15):.3f}",
        "-i", out_path, "-frames:v", "1", qc_final,
    ], "Generate QC final frame")

    # Sample one frame mid-beat for each slot into qc_beats.jpg
    tw, th = (216, 384) if H > W else (384, 216)
    qc_tiles = []
    for i, st_t in enumerate(slots):
        sample_t = min(total_dur - 0.05, st_t + slot_step * 0.45)
        tp = os.path.join(qc_dir, f"b_{i:02d}.jpg")
        run([
            FFMPEG, "-y", "-v", "error", "-ss", f"{sample_t:.3f}", "-i", out_path,
            "-frames:v", "1", "-vf", f"scale={tw}:{th}", tp,
        ])
        _stamp_badge(tp, slot_labels[i] if i < len(slot_labels) else f"B{i + 1}")
        qc_tiles.append(tp)
    cols = 4
    rows = []
    for r in range(0, len(qc_tiles), cols):
        chunk = qc_tiles[r:r + cols]
        rp = os.path.join(qc_dir, f"row_{r}.jpg")
        run([FFMPEG, "-y", "-v", "error"] + sum([["-i", p] for p in chunk], []) + ["-filter_complex", f"hstack=inputs={len(chunk)}", rp])
        rows.append(rp)
    qc_beats = os.path.join(qc_dir, "qc_beats.jpg")
    if len(rows) == 1:
        os.replace(rows[0], qc_beats)
    else:
        run([FFMPEG, "-y", "-v", "error"] + sum([["-i", p] for p in rows], []) + ["-filter_complex", f"vstack=inputs={len(rows)}", qc_beats])
        for rp in rows:
            os.remove(rp)
    for tp in qc_tiles:
        os.remove(tp)

    print(json.dumps({
        "status": "success",
        "output": out_path,
        "aspect": aspect,
        "resolution": f"{W}x{H}",
        "fps": FPS,
        "duration": total_dur,
        "qc_final": qc_final,
        "qc_beats": qc_beats,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
