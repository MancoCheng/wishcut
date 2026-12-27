"""
贴脸逐词大字 + 发丝抠图景深遮挡 + 关键词弹簧急推与甩镜动态模糊。
- 所有字图缓存均以不可变值 `(text, font_spec, size, color)` 为 Key，彻底避免 `id(style)` 内存复用错图 Bug。
- 支持横竖屏自适应与优雅降级（无遮罩时自动跳过遮挡步骤，正常出前景字）。
"""
import math
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from core import env, glass as G


@lru_cache(maxsize=512)
def render_word_rgba(text: str, font_spec: str, size: int, color: tuple[int, int, int]) -> Image.Image:
    f = env.load_font(font_spec, size)
    x0, y0, x1, y1 = f.getbbox(text)
    pad = int(size * 0.35)
    tw, th = max(1, (x1 - x0) + pad * 2), max(1, (y1 - y0) + pad * 2)
    im = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    sh = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(sh).text((pad - x0, pad - y0 + max(3, int(size * 0.025))), text, font=f, fill=(0, 0, 0, 120))
    sh = sh.filter(ImageFilter.GaussianBlur(max(3, size * 0.03)))
    im.alpha_composite(sh)
    ImageDraw.Draw(im).text((pad - x0, pad - y0), text, font=f, fill=(*color, 255))
    return im


def _resolve_color(c, style: dict) -> tuple[int, int, int]:
    if isinstance(c, str):
        return tuple(style.get("colors", {}).get(c, (246, 243, 236)))
    return tuple(int(v) for v in c)


def _resolve_word_font(word: dict, style: dict) -> str:
    if word.get("font"):
        return word["font"]
    fonts = style.get("fonts", {})
    txt = word.get("text", "")
    is_ascii = all(ord(ch) < 128 for ch in txt)
    if is_ascii and word.get("kind") == "hit":
        return fonts.get("en_big") or fonts["zh"]
    if word.get("kind") == "hit":
        return fonts.get("zh_heavy") or fonts["zh"]
    return fonts["zh"]


def camera_at(block: dict, t: float, style: dict, W: int, H: int) -> tuple[float, float, float, float]:
    kcfg = style.get("kinetic", {})
    cs_f, cs_z = kcfg.get("camera_spring", (4.6, 0.58))
    moves = block.get("moves") or [{"t": block["t0"], "cam": [W / 2.0, H / 2.0, 1.06, 0.0]}]
    cx, cy, z, rot = [float(v) for v in moves[0]["cam"]]
    for m in moves[1:]:
        mt = float(m["t"])
        if t >= mt:
            e = G.spring(t - mt, cs_f, cs_z)
            nx, ny, nz, nr = [float(v) for v in m["cam"]]
            cx, cy, z, rot = G.lerp(cx, nx, e), G.lerp(cy, ny, e), G.lerp(z, nz, e), G.lerp(rot, nr, e)
    z += float(kcfg.get("camera_push", 0.025)) * max(0.0, t - float(block["t0"]))

    dx = dy = 0.0
    for st, amp in block.get("shakes", []):
        dt = t - float(st)
        if 0.0 <= dt < 0.32:
            env_a = math.exp(-14.0 * dt) * float(amp)
            dx += math.sin(dt * 78.0) * env_a
            dy += math.cos(dt * 64.0) * env_a * 0.7
    return cx + dx, cy + dy, z, rot


def sample_cam(im: Image.Image, cx: float, cy: float, z: float, rot: float, W: int, H: int) -> Image.Image:
    sw, sh = im.size
    z_eff = max(z, 1.0 + abs(math.sin(math.radians(rot))) * 0.6)
    vw, vh = sw / z_eff, sh / z_eff
    cx_c = G.clamp(cx, vw / 2.0, sw - vw / 2.0)
    cy_c = G.clamp(cy, vh / 2.0, sh - vh / 2.0)

    ang = math.radians(-rot)
    ca, sa = math.cos(ang), math.sin(ang)
    sx, sy = vw / W, vh / H
    a, b = ca * sx, -sa * sy
    c = cx_c - a * (W / 2.0) - b * (H / 2.0)
    d, e = sa * sx, ca * sy
    f = cy_c - d * (W / 2.0) - e * (H / 2.0)
    return im.transform((W, H), Image.AFFINE, (a, b, c, d, e, f), Image.BICUBIC)


def _place_rgba(dst: Image.Image, im: Image.Image, cx: float, cy: float, scale: float = 1.0, alpha: float = 1.0):
    if scale <= 0.01 or alpha <= 0.01:
        return
    nw, nh = max(1, int(im.width * scale)), max(1, int(im.height * scale))
    r = im.resize((nw, nh), Image.BICUBIC) if abs(scale - 1.0) > 0.005 else im.copy()
    if alpha < 0.99:
        r.putalpha(r.getchannel("A").point(lambda v: int(v * alpha)))
    dst.paste(r, (int(cx - nw / 2), int(cy - nh / 2)), r)


def render_kinetic_frame(
    src_im: Image.Image, fg_mask_raw: Image.Image | None, block: dict, t: float, fps: float, style: dict,
) -> Image.Image:
    W, H = src_im.size
    kcfg = style.get("kinetic", {})
    cx, cy, z, rot = camera_at(block, t, style, W, H)
    pcx, pcy, pz, prot = camera_at(block, max(float(block["t0"]), t - 1.0 / fps), style, W, H)
    speed = math.hypot(cx - pcx, cy - pcy) + abs(z - pz) * 600.0 + abs(rot - prot) * 18.0

    whip_th = float(kcfg.get("whip_threshold", 28.0))
    if speed > whip_th:
        n_samp = min(int(kcfg.get("whip_max_samples", 7)), 3 + int(speed / 24.0))
        acc = None
        for s in range(n_samp):
            ts = max(float(block["t0"]), t - (s / n_samp) * (0.85 / fps))
            scx, scy, sz, srot = camera_at(block, ts, style, W, H)
            arr = np.asarray(sample_cam(src_im, scx, scy, sz, srot, W, H), np.float32)
            acc = arr if acc is None else (acc + arr)
        bg = Image.fromarray(np.clip(acc / n_samp, 0, 255).astype(np.uint8), "RGB")
    else:
        bg = sample_cam(src_im, cx, cy, z, rot, W, H)

    base_cx, base_cy = W / 2.0, H * 0.43 if H >= W else H / 2.0
    cam_dx = (base_cx - cx) * 0.35
    cam_dy = (base_cy - cy) * 0.35

    hf, hz = kcfg.get("hit_spring", (3.2, 0.52))
    h_scale = float(kcfg.get("hit_from_scale", 1.34))
    h_jit = float(kcfg.get("hit_jitter", 6.0))
    fl_x_amp, fl_y_amp = float(kcfg.get("float_x", 3.2)), float(kcfg.get("float_y", 4.0))

    def draw_layer(target: Image.Image, behind_flag: bool):
        for w in block.get("words", []):
            if bool(w.get("behind", False)) != behind_flag:
                continue
            lt = t - float(w["t"])
            if lt < 0 or (w.get("until") is not None and t > float(w["until"])):
                continue
            kind = w.get("kind", "s")
            if kind == "hit":
                sc = G.lerp(h_scale, 1.0, G.spring(lt, hf, hz))
                al = G.clamp(lt / 0.045)
                jit = math.sin(lt * 95.0) * h_jit * max(0.0, 1.0 - lt / 0.22)
                dy_in = 0.0
                par = float(kcfg.get("parallax_big", 0.65))
            else:
                e = G.ease_out3(lt / 0.14)
                sc, al, jit = 1.0, G.clamp(lt / 0.065), 0.0
                dy_in = 14.0 * (1.0 - e)
                par = float(kcfg.get("parallax_small", 0.42))
            wx = float(w["cx"]) + cam_dx * par + math.sin(t * 2.1 + float(w["cx"]) * 0.01) * fl_x_amp + jit
            wy = float(w["cy"]) + cam_dy * par + math.cos(t * 1.7 + float(w["cy"]) * 0.01) * fl_y_amp + dy_in
            wim = render_word_rgba(w["text"], _resolve_word_font(w, style), int(w["size"]), _resolve_color(w.get("color", "white"), style))
            _place_rgba(target, wim, wx, wy, scale=sc, alpha=al)

    person = bg.copy() if fg_mask_raw is not None else None
    draw_layer(bg, behind_flag=True)
    if fg_mask_raw is not None and person is not None:
        fg_mask = sample_cam(fg_mask_raw, cx, cy, z, rot, W, H)
        bg.paste(person, (0, 0), fg_mask)
    draw_layer(bg, behind_flag=False)
    return bg
