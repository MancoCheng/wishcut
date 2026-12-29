#!/usr/bin/env python3
"""
wishcut 流式分段多核并行合成引擎：
- `--stills "1.2 4.8 8.9 11.7" --guides --sheet`：快速输出带安全线与字幕带的预览静帧
- `--range t0 t1`：局部渲染样片或单个修改段落
- 全片多核流式渲染：按段落边界分块并行渲染并无损拼接，支持音效与配乐混音。
"""
import argparse
import math
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent.parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))
from core import audio as A, env, glass as G, kinetic as K, masks as M, timeline as TL


class StreamVideo:
    """流式视频解码器：按需读取当前窗口帧，保持低内存占用。"""

    def __init__(self, path: str, w: int, h: int, fps: int, offset: float = 0.0, fit: str = "cover"):
        self.path = path
        self.w, self.h, self.fps = int(w), int(h), int(fps)
        self.offset = float(offset)
        self.fit = fit
        self.proc = None
        self.next_n = -1
        self.last_n = -1
        self.last_im: Image.Image | None = None
        self.eof = False

        if fit == "native":
            info = env.probe_media(path)
            self.out_w, self.out_h = info["width"], info["height"]
            self.vf = f"fps={self.fps}"
        else:
            self.out_w, self.out_h = self.w, self.h
            self.vf = (
                f"fps={self.fps},"
                f"scale={self.w}:{self.h}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={self.w}:{self.h}"
            )

    def _open(self, frame_n: int):
        self.close()
        ff = env.find_tool("ffmpeg")
        t_seek = max(0.0, frame_n / self.fps)
        cmd = [
            ff, "-v", "error", "-ss", f"{t_seek:.4f}", "-i", self.path,
            "-an", "-vf", self.vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=self.out_w * self.out_h * 3 * 2)
        self.next_n = frame_n
        self.eof = False

    def _read_next(self) -> Image.Image:
        sz = self.out_w * self.out_h * 3
        data = b"" if self.eof or self.proc is None else self.proc.stdout.read(sz)
        self.next_n += 1
        if len(data) == sz:
            self.last_im = Image.frombytes("RGB", (self.out_w, self.out_h), data)
            return self.last_im
        self.eof = True
        return self.last_im if self.last_im is not None else Image.new("RGB", (self.out_w, self.out_h), (14, 16, 22))

    def at(self, t: float) -> Image.Image:
        n = max(0, int(round((t + self.offset) * self.fps)))
        if n == self.last_n and self.last_im is not None:
            return self.last_im
        if self.proc is None or n < self.next_n or n - self.next_n > 35:
            self._open(n)
        while self.next_n < n:
            self._read_next()
        im = self._read_next()
        self.last_n = n
        return im

    def close(self):
        if self.proc is not None:
            try:
                self.proc.stdout.close()
                self.proc.kill()
                self.proc.wait(timeout=3)
            except Exception:
                pass
            self.proc = None


class FrameRenderer:
    def __init__(self, tl: dict, mask_model: str | None = None):
        self.tl = tl
        self.W = int(tl["canvas"]["w"])
        self.H = int(tl["canvas"]["h"])
        self.FPS = int(tl["canvas"]["fps"])
        self.total_dur = TL.end_time(tl)
        self.style = tl["_style"]
        self.videos: dict[str, StreamVideo] = {}
        self.item_videos: dict[tuple, StreamVideo] = {}
        self._mask_model = mask_model or tl.get("mask_model")
        self._seg: M.PersonSegmenter | None = None

    def _get_seg(self) -> M.PersonSegmenter:
        if self._seg is None:
            self._seg = M.PersonSegmenter(self._mask_model)
        return self._seg

    def video(self, key: str) -> StreamVideo:
        if key not in self.videos:
            s = self.tl["sources"][key]
            self.videos[key] = StreamVideo(s["_abs_path"], self.W, self.H, self.FPS, s.get("offset", 0.0), s.get("fit", "cover"))
        return self.videos[key]

    def item_video(self, seg_i: int, it_i: int, key: str) -> StreamVideo:
        k = (seg_i, it_i)
        if k not in self.item_videos:
            s = self.tl["sources"][key]
            self.item_videos[k] = StreamVideo(s["_abs_path"], self.W, self.H, self.FPS, s.get("offset", 0.0), s.get("fit", "native"))
        return self.item_videos[k]

    def _base_frame(self, seg: dict, t: float) -> Image.Image:
        b = seg.get("base") or {"source": seg.get("source")}
        if b.get("source"):
            fr = self.video(b["source"]).at(t).copy()
            zoom = seg.get("zoom") or b.get("zoom")
            if zoom:
                z = float(zoom[0]) if isinstance(zoom, list) else float(zoom)
                if z > 1.001:
                    cx = float(zoom[1]) if isinstance(zoom, list) and len(zoom) > 1 else 0.5
                    cy = float(zoom[2]) if isinstance(zoom, list) and len(zoom) > 2 else 0.5
                    nw, nh = self.W / z, self.H / z
                    x0 = G.clamp(cx * self.W - nw / 2, 0, self.W - nw)
                    y0 = G.clamp(cy * self.H - nh / 2, 0, self.H - nh)
                    fr = fr.resize((self.W, self.H), Image.BICUBIC, box=(x0, y0, x0 + nw, y0 + nh))
            return fr
        if b.get("color"):
            return Image.new("RGB", (self.W, self.H), tuple(b["color"]))
        return Image.new("RGB", (self.W, self.H), (16, 18, 24))

    def _draw_subtitle(self, fr: Image.Image, t: float, seg_type: str):
        sub_cfg = self.tl.get("subtitles") or {}
        if seg_type in sub_cfg.get("hide_in", ["kinetic"]):
            return
        active = next((s for s in sub_cfg.get("items", []) if float(s["t0"]) <= t <= float(s["t1"])), None)
        if not active:
            return
        st = self.style.get("subtitle", {})
        txt = active["text"]
        size = int(st.get("size", 70))
        f = env.load_font(self.style["fonts"]["zh"], size)
        tw, th = int(f.getlength(txt)) + 44, int(size * 1.8)
        layer = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
        sh = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
        ImageDraw.Draw(sh).text((tw / 2, th / 2 + 4), txt, font=f, fill=(0, 0, 0, int(st.get("shadow_alpha", 175))), anchor="mm")
        layer.alpha_composite(sh.filter(ImageFilter.GaussianBlur(5)))
        col = tuple(st.get("color", (255, 255, 255)))
        ImageDraw.Draw(layer).text((tw / 2, th / 2), txt, font=f, fill=(*col, 252), anchor="mm")
        y_ratio = float(st.get("y_ratio", 0.70) if self.H >= self.W else st.get("y_ratio_landscape", 0.87))
        fr.paste(layer, (int(self.W / 2 - tw / 2), int(self.H * y_ratio - th / 2)), layer)

    def render_at(self, t: float) -> Image.Image:
        segs = self.tl["segments"]
        idx = next((i for i, s in enumerate(segs) if float(s["t0"]) <= t < float(s["t1"])), None)
        if idx is None:
            return Image.new("RGB", (self.W, self.H), (14, 16, 22))
        seg = segs[idx]
        st = TL.deep_merge(self.style, seg.get("style"))
        stype = seg["type"]
        lt_seg = t - float(seg["t0"])
        dur_seg = float(seg["t1"]) - float(seg["t0"])

        if stype == "kinetic":
            src_im = self.video(seg["source"]).at(t)
            blk = next((b for b in seg.get("blocks", []) if float(b["t0"]) <= t < float(b["t1"])), seg["blocks"][-1])
            need_mask = any(w.get("behind", False) for w in blk.get("words", []))
            fg_mask = self._get_seg().segment(src_im) if need_mask else None
            fr = K.render_kinetic_frame(src_im, fg_mask, blk, t, self.FPS, st)
        elif stype == "chapter":
            fr = self._base_frame(seg, t)
            fr = G.draw_chapter(fr, seg.get("title", ""), seg.get("sub", ""), seg.get("badge", ""), lt_seg, dur_seg, t, st)
        elif stype == "glass":
            src_clear = self._base_frame(seg, t)
            fr = src_clear.copy()
            for j, it in enumerate(seg.get("items", [])):
                lt = t - float(it["t"])
                dur = float(it.get("dur", float(seg["t1"]) - float(it["t"])))
                if lt <= 0 or lt > dur:
                    continue
                k = it["kind"]
                if k == "defocus":
                    e_in = G.ease_out3(lt / 0.28)
                    e_out = G.ease_io3((lt - dur + 0.28) / 0.28)
                    fr = G.defocus_bg(fr, e_in * (1.0 - e_out), dim=float(it.get("dim", 0.36)))
                elif k == "capsule":
                    G.draw_capsule(fr, float(it["x"]), float(it["y"]), it["text"], lt, dur, t, st,
                                   badge=it.get("badge", ""), size=it.get("size"))
                elif k == "droplet_merge":
                    G.draw_droplet_merge(fr, it["left"], it["right"], it["merged"], float(it["y"]), lt, dur, t, st)
                elif k == "checklist":
                    G.draw_checklist(
                        fr, float(it.get("x", self.W / 2)), float(it.get("y", self.H * 0.42)),
                        it.get("items", []), lt, dur, t, st,
                        title=it.get("title", ""), badge=it.get("badge", ""),
                        w=it.get("w"), size=it.get("size"),
                    )
                elif k == "metric":
                    G.draw_metric(
                        fr, float(it.get("x", self.W / 2)), float(it.get("y", self.H * 0.42)),
                        lt, dur, t, st,
                        label=it.get("label", ""),
                        from_val=float(it.get("from_val", 0.0)), to_val=float(it.get("to_val", 100.0)),
                        prefix=it.get("prefix", ""), suffix=it.get("suffix", ""),
                        decimals=int(it.get("decimals", 0)), delta=it.get("delta", ""),
                        sub=it.get("sub", ""), w=it.get("w"),
                        left=it.get("left"), right=it.get("right"), vs=it.get("vs", "VS"),
                    )
                elif k == "quote":
                    G.draw_quote(
                        fr, float(it.get("x", self.W / 2)), float(it.get("y", self.H * 0.56)),
                        it.get("text", ""), lt, dur, t, st,
                        author=it.get("author", ""), source=it.get("source", ""),
                        highlight=it.get("highlight", ""), w=it.get("w"), size=it.get("size"),
                    )
                elif k == "card":
                    if it.get("source"):
                        tt = float(it.get("src_start", 0.0)) + lt
                        b_im = self.item_video(idx, j, it["source"]).at(tt)
                    else:
                        b_im = Image.open(it["image"]).convert("RGB")
                    pip = src_clear if it.get("pip", False) else None
                    G.draw_card(
                        fr, b_im, float(it["x"]), float(it["y"]), int(it["w"]), int(it["h"]),
                        lt, dur, t, st, crop=it.get("crop"), pip_src=pip, pip_crop=it.get("pip_crop"),
                        progress_total=self.total_dur if it.get("progress", False) else None,
                    )
        else:
            fr = self._base_frame(seg, t)

        self._draw_subtitle(fr, t, stype)
        return fr

    def close(self):
        for v in list(self.videos.values()) + list(self.item_videos.values()):
            v.close()
        if self._seg is not None:
            self._seg.close()


def draw_guides(im: Image.Image) -> Image.Image:
    out = im.copy()
    d = ImageDraw.Draw(out, "RGBA")
    sz = TL.safe_zone(out.width, out.height)
    d.rectangle((sz["x_min"], sz["y_min"], sz["x_max"], sz["y_max"]), outline=(255, 70, 70, 210), width=4)
    d.rectangle((sz["x_min"], sz["sub_y_min"], sz["x_max"], sz["sub_y_max"]), outline=(255, 220, 60, 210), fill=(255, 220, 60, 35), width=3)
    return out


def _render_chunk_worker(args_tuple):
    """独立进程流式渲染单个时间区间并输出临时分块 MP4。"""
    tl_path, mask_model, n0, n1, chunk_mp4, crf = args_tuple
    tl = TL.load_timeline(tl_path)
    W, H, FPS = int(tl["canvas"]["w"]), int(tl["canvas"]["h"]), int(tl["canvas"]["fps"])
    ff = env.find_tool("ffmpeg")
    renderer = FrameRenderer(tl, mask_model=mask_model)
    cmd = [
        ff, "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-an", "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-video_track_timescale", "60000", "-bf", "0", str(chunk_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for n in range(n0, n1):
            fr = renderer.render_at(n / FPS)
            proc.stdin.write(fr.convert("RGB").tobytes())
        proc.stdin.close()
        ret = proc.wait()
        if ret != 0:
            err = proc.stderr.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"分块编码失败 [{n0}..{n1}] code={ret}: {err[-600:]}")
    finally:
        renderer.close()
    return str(chunk_mp4), n1 - n0


def render_stills(tl_path: str, times: list[float], out_dir: Path, guides: bool, sheet: bool, mask_model: str | None):
    tl = TL.load_timeline(tl_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    renderer = FrameRenderer(tl, mask_model=mask_model)
    imgs = []
    t0 = time.perf_counter()
    try:
        for t in times:
            im = renderer.render_at(t)
            if guides:
                im = draw_guides(im)
            p = out_dir / f"still_{t:06.2f}s.jpg"
            im.save(p, quality=92)
            imgs.append((t, im))
    finally:
        renderer.close()
    if sheet and imgs:
        W, H = imgs[0][1].size
        sw = 432 if H >= W else 640
        sh = int(round(sw * H / W))
        cols = min(len(imgs), 5 if H >= W else 3)
        rows = math.ceil(len(imgs) / cols)
        canvas = Image.new("RGB", (cols * sw, rows * sh), (10, 12, 18))
        for i, (_, im) in enumerate(imgs):
            r, c = divmod(i, cols)
            canvas.paste(im.resize((sw, sh), Image.LANCZOS), (c * sw, r * sh))
        sp = out_dir / "stills_sheet.jpg"
        canvas.save(sp, quality=92)
        print(f"已输出静帧总览：{sp}（{len(imgs)} 帧，耗时 {time.perf_counter() - t0:.2f}s）")


def render_video(
    tl_path: str, out_mp4: str, t0: float | None, t1: float | None,
    workers: int, crf: int, mask_model: str | None, no_audio: bool,
):
    tl = TL.load_timeline(tl_path)
    errs, warns = TL.check_timeline(tl)
    for w in warns:
        print("WARN :", w, flush=True)
    if errs:
        for e in errs:
            print("ERROR:", e, flush=True)
        raise SystemExit("时间轴体检未通过，已阻止渲染。")

    FPS = int(tl["canvas"]["fps"])
    start_s = 0.0 if t0 is None else float(t0)
    end_s = TL.end_time(tl) if t1 is None else float(t1)
    n0, n1 = int(round(start_s * FPS)), int(round(end_s * FPS))
    total_f = n1 - n0
    if total_f <= 0:
        raise ValueError("渲染帧数必须大于 0")

    n_workers = env.recommended_workers(workers)
    n_chunks = min(total_f, max(1, n_workers * 2))
    step = math.ceil(total_f / n_chunks)

    t_start = time.perf_counter()
    print(f"[wishcut.composer] 启动 {n_workers} 核流式并行渲染：{total_f} 帧 [{start_s:.2f}s .. {end_s:.2f}s]...", flush=True)

    with tempfile.TemporaryDirectory(prefix="wishcut_chunks_") as td:
        td_p = Path(td)
        jobs = []
        for i, fa in enumerate(range(n0, n1, step)):
            fb = min(fa + step, n1)
            jobs.append((tl["_path"], mask_model, fa, fb, str(td_p / f"chunk_{i:03d}.mp4"), crf))

        chunk_paths = []
        if n_workers == 1 or len(jobs) == 1:
            for j in jobs:
                cp, _ = _render_chunk_worker(j)
                chunk_paths.append(cp)
        else:
            with ProcessPoolExecutor(max_workers=n_workers) as ex:
                for cp, _ in ex.map(_render_chunk_worker, jobs):
                    chunk_paths.append(cp)

        ren_sec = time.perf_counter() - t_start
        print(f"      画面渲染完成：{total_f} 帧耗时 {ren_sec:.2f}s（{total_f / ren_sec:.1f} fps）", flush=True)

        manifest = td_p / "concat.txt"
        manifest.write_text("".join(f"file '{p}'\n" for p in chunk_paths), encoding="utf-8")

        ff = env.find_tool("ffmpeg")
        caps = env.ffmpeg_capabilities()
        out_p = Path(out_mp4).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)

        if no_audio:
            res = subprocess.run([
                ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(manifest),
                "-c:v", "copy", "-movflags", "+faststart", str(out_p),
            ], capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(f"拼接失败：{res.stderr[-600:]}")
        else:
            base_dir = Path(tl["_base_dir"])
            voice_p = None
            if tl.get("audio"):
                ap = Path(tl["audio"]).expanduser()
                voice_p = ap if ap.is_absolute() else (base_dir / ap).resolve()
            elif "aroll" in tl.get("sources", {}):
                voice_p = Path(tl["sources"]["aroll"]["_abs_path"])

            mix_wav = td_p / "mix.wav"
            v_off = float(tl.get("audio_offset", tl.get("sources", {}).get("aroll", {}).get("offset", 0.0))) + start_s
            A.render_sfx_and_mix(
                voice_p, end_s - start_s, mix_wav,
                sfx_cfg=tl.get("sfx"), music_cfg=tl.get("music"),
                base_dir=base_dir, voice_offset=v_off,
            )
            res = subprocess.run([
                ff, "-y", "-v", "error",
                "-f", "concat", "-safe", "0", "-i", str(manifest),
                "-i", str(mix_wav),
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", caps["a_encoder"], "-b:a", "256k", "-ar", "48000",
                "-movflags", "+faststart", "-shortest", str(out_p),
            ], capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(f"封装失败：{res.stderr[-600:]}")

    print(f"全部完成 -> {out_p} | 端到端总耗时 {time.perf_counter() - t_start:.2f}s", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="wishcut 流式多核并行合成器")
    ap.add_argument("timeline", help="timeline.json 路径")
    ap.add_argument("--stills", default=None, help="空格分隔秒数，如 '1.2 4.8 8.9 11.7'")
    ap.add_argument("--guides", action="store_true", help="静帧叠加红黄安全线")
    ap.add_argument("--sheet", action="store_true", help="静帧拼成手机总览图")
    ap.add_argument("--stills-dir", default="stills")
    ap.add_argument("--range", nargs=2, type=float, metavar=("T0", "T1"), default=None)
    ap.add_argument("--out", default="output/final.mp4")
    ap.add_argument("--workers", type=int, default=0, help="并行进程数（0=自动按CPU/内存安全推算）")
    ap.add_argument("--crf", type=int, default=15)
    ap.add_argument("--mask-model", default=None, help="MediaPipe selfie_multiclass_256x256.tflite 路径")
    ap.add_argument("--no-audio", action="store_true")
    args = ap.parse_args()

    if args.stills:
        ts = [float(x) for x in args.stills.split()]
        render_stills(args.timeline, ts, Path(args.stills_dir), args.guides, args.sheet, args.mask_model)
    else:
        t0, t1 = args.range if args.range else (None, None)
        render_video(args.timeline, args.out, t0, t1, args.workers, args.crf, args.mask_model, args.no_audio)
