"""
光学液态玻璃（Optical Liquid Glass）渲染引擎。
材质建模参考 Apple HIG / WWDC25 "Meet Liquid Glass" 与 MIT 开源项目 Hchen1218/alexcut：
- SDF 有符号距离场 + 圆弧厚度曲线边缘折射 + 外缘轻微 RGB 色散
- 背后实时亮度自适应 vibrancy（亮底深字、暗底白字）
- 双弹簧液滴生长、smin 双水滴平滑拉丝融合、玻璃大字折射、圆角玻璃边框录屏卡 + 圆形人像小窗 + 进度条
- 所有字体从 style 动态读取。
"""
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from core import env

LUMA = np.array((0.2126, 0.7152, 0.0722), np.float32)
DEFAULT_LIGHT = math.atan2(-0.83, -0.55)


def clamp(x: float, a: float = 0.0, b: float = 1.0) -> float:
    return max(a, min(b, x))


def lerp(a: float, b: float, p: float) -> float:
    return a + (b - a) * p


def ease_out3(p: float) -> float:
    p = clamp(p)
    return 1.0 - (1.0 - p) ** 3


def ease_io3(p: float) -> float:
    p = clamp(p)
    return 4.0 * p ** 3 if p < 0.5 else 1.0 - (-2.0 * p + 2.0) ** 3 / 2.0


def spring(t: float, f: float = 2.0, z: float = 0.62) -> float:
    if t <= 0:
        return 0.0
    w = 2.0 * math.pi * f
    if z >= 1.0:
        return 1.0 - math.exp(-w * t) * (1.0 + w * t)
    wd = w * math.sqrt(1.0 - z * z)
    return 1.0 - math.exp(-z * w * t) * (math.cos(wd * t) + z * w / wd * math.sin(wd * t))


def rrect_sdf(X, Y, cx: float, cy: float, hw: float, hh: float, r: float):
    qx = np.abs(X - cx) - (hw - r)
    qy = np.abs(Y - cy) - (hh - r)
    return np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0)) + np.minimum(np.maximum(qx, qy), 0.0) - r


def smin(a, b, k: float):
    """平滑并集：两块液态玻璃靠近时自然拉丝融合。"""
    h = np.clip(0.5 + 0.5 * (b - a) / max(k, 1e-4), 0.0, 1.0)
    return b + (a - b) * h - k * h * (1.0 - h)


def _bilinear(a, x, y):
    h, w = a.shape[:2]
    x = np.clip(x, 0.0, w - 1.001)
    y = np.clip(y, 0.0, h - 1.001)
    x0 = x.astype(np.int32)
    y0 = y.astype(np.int32)
    fx = x - x0
    fy = y - y0
    if a.ndim == 3:
        fx, fy = fx[..., None], fy[..., None]
    return (
        a[y0, x0] * (1.0 - fx) * (1.0 - fy)
        + a[y0, x0 + 1] * fx * (1.0 - fy)
        + a[y0 + 1, x0] * (1.0 - fx) * fy
        + a[y0 + 1, x0 + 1] * fx * fy
    )


def _clamp_box(fr: Image.Image, x0: float, y0: float, x1: float, y1: float, pad: int) -> tuple[int, int, int, int]:
    return (
        max(int(x0) - pad, 0),
        max(int(y0) - pad, 0),
        min(int(x1) + pad, fr.width),
        min(int(y1) + pad, fr.height),
    )


def _mat_params(style: dict, overrides: dict | None = None) -> dict:
    g = style.get("glass", {})
    p = {
        "tint": tuple(g.get("tint", (255, 255, 255))),
        "amount": float(g.get("amount", 0.055)),
        "bezel": float(g.get("bezel", 18.0)),
        "refract": float(g.get("refract", 24.0)),
        "blur": float(g.get("blur", 2.3)),
        "sat": float(g.get("sat", 1.24)),
        "bright": float(g.get("bright", 1.03)),
        "shadow": float(g.get("shadow", 0.22)),
        "rim": float(g.get("rim", 1.08)),
        "adapt": float(g.get("adapt", 1.0)),
        "alpha": 1.0,
        "light": DEFAULT_LIGHT,
        "dim": 0.0,
    }
    if overrides:
        for k, v in overrides.items():
            if k in p and v is not None:
                p[k] = tuple(v) if k == "tint" else float(v)
    return p


def render_glass_core(fr: Image.Image, box, d, ds, cov, **kw) -> float:
    x0, y0, x1, y1 = box
    crop = fr.crop(box)
    src = np.asarray(crop, np.float32)
    blur = kw["blur"]
    back = np.asarray(crop.filter(ImageFilter.GaussianBlur(blur)), np.float32) if blur > 0.3 else src
    Y, X = np.mgrid[y0:y1, x0:x1].astype(np.float32) + 0.5
    gy, gx = np.gradient(d)
    n = np.hypot(gx, gy) + 1e-5
    gx, gy = gx / n, gy / n

    u = np.clip(-d / max(kw["bezel"], 1.0), 0.0, 1.0)
    slope = (1.0 - u) / np.sqrt(np.maximum(1.0 - (1.0 - u) ** 2, 0.015))
    disp = kw["refract"] * np.clip(slope / 3.2, 0.0, 1.0)
    sx = X - x0 - gx * disp
    sy = Y - y0 - gy * disp
    px = _bilinear(back, sx, sy)
    k = disp * 0.05
    px[..., 0] = _bilinear(back[..., 0], sx - gx * k, sy - gy * k)
    px[..., 2] = _bilinear(back[..., 2], sx + gx * k, sy + gy * k)

    w = cov > 0.5
    L = float((src[w] @ LUMA).mean()) if w.any() else 128.0
    a = clamp((L - 135.0) / 90.0, -1.0, 1.0) * kw["adapt"]
    lum = (px @ LUMA)[..., None]
    px = lum + (px - lum) * kw["sat"]
    px = px * (kw["bright"] * (1.0 - 0.07 * max(a, 0.0)) * (1.0 + 0.10 * max(-a, 0.0)))
    px = px + (np.array(kw["tint"], np.float32) - px) * kw["amount"] * (1.0 + 0.65 * max(-a, 0.0))
    if kw["dim"] > 0:
        px = px * (1.0 - kw["dim"])

    L2 = np.array((math.cos(kw["light"]), math.sin(kw["light"])), np.float32)
    lit = gx * L2[0] + gy * L2[1]
    edge = np.exp(-((d + 0.9) / 1.05) ** 2)
    soft = np.exp(-((d + 3.2) / 3.4) ** 2)
    hot = np.maximum(lit, 0.0) ** 3
    cold = np.maximum(-lit, 0.0) ** 3
    rim = kw["rim"]
    spec = (edge * (0.24 + 1.12 * hot + 0.52 * cold) + soft * (0.06 + 0.36 * hot + 0.15 * cold)) * rim
    inner = np.exp(np.minimum(d, 0.0) / 9.0) * (0.025 + 0.11 * hot) * rim
    px = px + (255.0 - px) * np.clip(spec + inner, 0.0, 1.0)[..., None]

    out = src
    alpha = kw["alpha"]
    if kw["shadow"] > 0:
        sh_k = kw["shadow"] * alpha * (1.25 - 0.55 * clamp((L - 90.0) / 130.0))
        sh = sh_k * np.maximum(np.exp(-np.maximum(ds, 0.0) / 22.0) - 0.04, 0.0) * np.clip(0.5 + ds / 14.0, 0.0, 1.0)
        out = src * (1.0 - sh[..., None]) + np.array((16, 20, 34), np.float32) * sh[..., None]

    c = (cov * alpha)[..., None]
    res = out * (1.0 - c) + px * c
    fr.paste(Image.fromarray(np.clip(res + 0.5, 0, 255).astype(np.uint8)), (x0, y0))
    return L


def draw_glass_field(fr: Image.Image, bounds, fn, style: dict, overrides: dict | None = None) -> float:
    p = _mat_params(style, overrides)
    if p["alpha"] <= 0.01:
        return 128.0
    pad = int(max(p["refract"], 68)) + 6
    box = _clamp_box(fr, *bounds, pad)
    if box[2] - box[0] < 4 or box[3] - box[1] < 4:
        return 128.0
    Y, X = np.mgrid[box[1]:box[3], box[0]:box[2]].astype(np.float32) + 0.5
    d = fn(X, Y)
    ds = fn(X, Y - 15.0) - 3.0
    cov = np.clip(0.5 - d, 0.0, 1.0)
    return render_glass_core(fr, box, d, ds, cov, **p)


def draw_glass_rrect(fr: Image.Image, cx: float, cy: float, w: float, h: float, style: dict, r: float | None = None, overrides: dict | None = None) -> float:
    if w < 2 or h < 2:
        return 128.0
    r = min(r if r is not None else h / 2.0, w / 2.0, h / 2.0)
    return draw_glass_field(
        fr, (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0),
        lambda X, Y: rrect_sdf(X, Y, cx, cy, w / 2.0, h / 2.0, r),
        style, overrides,
    )


def draw_glass_glyphs(fr: Image.Image, text: str, cx: float, cy: float, size: int, style: dict, alpha: float = 1.0, t_global: float = 0.0, soft: float = 4.2):
    if alpha <= 0.01 or not text:
        return
    g = style.get("glass", {})
    font_spec = style["fonts"].get("zh_heavy") or style["fonts"]["zh"]
    f = env.load_font(font_spec, size)
    x0, y0, x1, y1 = f.getbbox(text)
    pad = int(size * 0.22)
    mask = Image.new("L", (x1 - x0 + pad * 2, y1 - y0 + pad * 2), 0)
    ImageDraw.Draw(mask).text((pad - x0, pad - y0), text, font=f, fill=255)
    gx0, gy0 = int(cx - mask.width / 2), int(cy - mask.height / 2)

    cv = Image.new("L", fr.size, 0)
    cv.paste(mask, (gx0, gy0))
    box = _clamp_box(fr, gx0, gy0, gx0 + mask.width, gy0 + mask.height, 76)
    c = cv.crop(box)
    rng = soft * 2.6
    d = (0.5 - np.asarray(c.filter(ImageFilter.GaussianBlur(soft)), np.float32) / 255.0) * 2.0 * rng
    sh = Image.new("L", c.size, 0)
    sh.paste(c, (0, 14))
    ds = (0.5 - np.asarray(sh.filter(ImageFilter.GaussianBlur(16)), np.float32) / 255.0) * 155.0
    cov = np.asarray(c, np.float32) / 255.0
    p = _mat_params(style, {
        "alpha": alpha,
        "refract": g.get("glass_text_refract", 32.0),
        "bezel": 20.0,
        "blur": 2.0,
        "rim": g.get("glass_text_rim", 1.55),
        "amount": g.get("glass_text_amount", 0.09),
        "bright": g.get("glass_text_bright", 1.12),
        "shadow": 0.32,
        "light": DEFAULT_LIGHT + 0.40 * math.sin(t_global * 1.8),
    })
    render_glass_core(fr, box, d, ds, cov, **p)


def defocus_bg(fr: Image.Image, e: float, dim: float = 0.30) -> Image.Image:
    if e <= 0.001:
        return fr
    W, H = fr.size
    b = fr.resize((max(1, W // 4), max(1, H // 4)), Image.BILINEAR)
    b = b.filter(ImageFilter.GaussianBlur(11.0 * e)).resize((W, H), Image.BICUBIC)
    b = Image.blend(b, Image.new("RGB", (W, H), (16, 19, 30)), dim * e)
    return Image.blend(fr, b, clamp(e * 2.6))


def draw_text_reveal(
    fr: Image.Image, text: str, cx: float, cy: float, size: int, color: tuple,
    lt: float, style: dict, alpha: float = 1.0, shadow_alpha: int = 0, font_spec: str | None = None,
):
    if lt <= 0 or alpha <= 0.01 or not text:
        return
    f = env.load_font(font_spec or style["fonts"]["zh"], size)
    total_w = f.getlength(text)
    x = cx - total_w / 2.0
    for i, ch in enumerate(text):
        adv = f.getlength(text[: i + 1]) - f.getlength(text[:i])
        e = ease_out3((lt - i * 0.022) / 0.24)
        if e > 0.01 and ch != " ":
            a = int(255 * e * alpha)
            cw = max(1, int(adv) + 24)
            ch_h = int(size * 1.65)
            im = Image.new("RGBA", (cw, ch_h), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            if shadow_alpha > 0:
                d.text((12, ch_h / 2 + 3), ch, font=f, fill=(10, 12, 20, int(shadow_alpha * e * alpha)), anchor="lm")
            d.text((12, ch_h / 2), ch, font=f, fill=(*color, a), anchor="lm")
            fr.paste(im, (int(x) - 12, int(cy - ch_h / 2 + 10.0 * (1.0 - e))), im)
        x += adv


def draw_capsule(
    fr: Image.Image, cx: float, cy: float, text: str, lt: float, dur: float,
    t_global: float, style: dict, badge: str = "", size: int | None = None,
):
    if lt <= 0 or lt > dur:
        return
    g = style.get("glass", {})
    colors = style.get("colors", {})
    size = int(size or g.get("capsule_size", 40))
    f_txt = env.load_font(style["fonts"]["zh"], size)
    f_bdg = env.load_font(style["fonts"].get("en_big") or style["fonts"]["zh"], int(size * 0.72))
    txt_w = f_txt.getlength(text)
    bdg_w = max(56, f_bdg.getlength(badge) + 28) if badge else 0
    gap = 18 if badge else 0
    target_w = 68 + bdg_w + gap + txt_w
    target_h = size * 2.05

    a_w, a_h = spring(lt, 1.75, 0.58), spring(lt, 2.65, 0.52)
    out = ease_io3((lt - dur + 0.22) / 0.22)
    s0 = target_h * 0.56
    gw = lerp(lerp(s0, target_w, a_w), s0 * 0.6, out)
    gh = lerp(lerp(s0, target_h, a_h), s0 * 0.6, out)
    al = clamp(lt / 0.06) * (1.0 - out)
    if al <= 0.01:
        return

    light = DEFAULT_LIGHT + 0.30 * math.sin(t_global * 1.4)
    L = draw_glass_rrect(fr, cx, cy, gw, gh, style, overrides={"alpha": al, "light": light})

    thresh = g.get("vibrancy_threshold", 152)
    ink = tuple(colors.get("ink_dark", (20, 24, 34))) if L > thresh else (255, 255, 255)
    sh = 0 if L > thresh else 130
    inner_lt = lt - 0.13
    if inner_lt <= 0:
        return

    left_x = cx - (bdg_w + gap + txt_w) / 2.0
    if badge:
        be = ease_out3(inner_lt / 0.22) * al
        bh, bw = int(size * 1.18), int(bdg_w)
        ov = Image.new("RGBA", (bw + 8, bh + 8), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        accent = tuple(colors.get("accent", (245, 182, 58)))
        od.rounded_rectangle((4, 4, bw + 4, bh + 4), radius=bh // 2, fill=(*accent, int(240 * be)))
        od.text((4 + bw / 2, 4 + bh / 2 - 1), badge, font=f_bdg, fill=(18, 20, 28, int(255 * be)), anchor="mm")
        fr.paste(ov, (int(left_x - 4), int(cy - bh / 2 - 4 + 8 * (1 - be))), ov)

    draw_text_reveal(fr, text, left_x + bdg_w + gap + txt_w / 2.0, cy, size, ink, inner_lt, style, alpha=al, shadow_alpha=sh)


def draw_droplet_merge(
    fr: Image.Image, left_text: str, right_text: str, merged_text: str,
    cy: float, lt: float, dur: float, t_global: float, style: dict,
):
    if lt <= 0 or lt > dur:
        return
    cx_mid = fr.width / 2.0
    in_e = spring(lt, 2.2, 0.58)
    out_e = ease_io3((lt - dur + 0.30) / 0.30)
    al = clamp(lt / 0.08) * (1.0 - out_e)
    if al <= 0.01:
        return

    merge_p = ease_io3((lt - dur * 0.28) / max(0.45, dur * 0.28))
    sep = lerp(225.0, 108.0, merge_p)
    hw = lerp(175.0, 232.0, merge_p) * lerp(0.55, 1.0, in_e) * lerp(1.0, 0.5, out_e)
    hh = 52.0 * lerp(0.55, 1.0, in_e) * lerp(1.0, 0.5, out_e)
    r = min(hh, hw)
    smooth_k = lerp(22.0, 62.0, merge_p)
    cx1, cx2 = cx_mid - sep, cx_mid + sep
    light = DEFAULT_LIGHT + 0.55 * math.sin(t_global * 2.0)

    def sdf_two(X, Y):
        return smin(rrect_sdf(X, Y, cx1, cy, hw, hh, r), rrect_sdf(X, Y, cx2, cy, hw, hh, r), smooth_k)

    bounds = (cx1 - hw - 10, cy - hh - 10, cx2 + hw + 10, cy + hh + 10)
    draw_glass_field(fr, bounds, sdf_two, style, overrides={"alpha": al, "refract": 25.0, "rim": 1.22, "light": light})

    accent = tuple(style.get("colors", {}).get("accent", (245, 182, 58)))
    pre_a = clamp(1.0 - (merge_p - 0.25) / 0.35) * al
    post_a = clamp((merge_p - 0.42) / 0.35) * al
    if pre_a > 0.02:
        draw_text_reveal(fr, left_text, cx1, cy, 40, (255, 255, 255), lt - 0.10, style, alpha=pre_a, shadow_alpha=110)
        draw_text_reveal(fr, right_text, cx2, cy, 40, accent, lt - 0.18, style, alpha=pre_a, shadow_alpha=110)
    if post_a > 0.02:
        draw_text_reveal(fr, merged_text, cx_mid, cy, 44, (255, 255, 255), lt - dur * 0.36, style, alpha=post_a, shadow_alpha=115)


def draw_card(
    fr: Image.Image, broll_im: Image.Image, cx: float, cy: float, w: int, h: int,
    lt: float, dur: float, t_global: float, style: dict,
    crop: list[float] | None = None, pip_src: Image.Image | None = None,
    pip_crop: list[float] | None = None, progress_total: float | None = None,
):
    if lt <= 0 or lt > dur:
        return
    g = style.get("glass", {})
    e_out = ease_io3((lt - dur + 0.25) / 0.25)
    vis = clamp(lt / 0.12) * (1.0 - e_out)
    if vis <= 0.01:
        return

    s = lerp(0.90, 1.0, spring(lt, 2.2, 0.72)) * lerp(1.0, 0.94, e_out)
    cw, ch = int(w * s), int(h * s)
    r = int(g.get("card_radius", 36) * s)
    border = int(g.get("card_border", 8))
    light = DEFAULT_LIGHT + 0.25 * math.sin(t_global * 1.2)
    draw_glass_rrect(fr, cx, cy, cw + border * 2, ch + border * 2, style, r=r + border,
                     overrides={"alpha": vis, "refract": 26.0, "rim": 1.25, "light": light})

    sub = broll_im
    if crop and len(crop) == 4:
        bw, bh = broll_im.size
        sub = broll_im.crop((int(bw * crop[0]), int(bh * crop[1]), int(bw * crop[2]), int(bh * crop[3])))
    k = max(cw / max(sub.width, 1), ch / max(sub.height, 1))
    tw, th = max(1, int(sub.width * k)), max(1, int(sub.height * k))
    pic = sub.resize((tw, th), Image.LANCZOS).crop(((tw - cw) // 2, (th - ch) // 2, (tw - cw) // 2 + cw, (th - ch) // 2 + ch)).convert("RGBA")
    m = Image.new("L", (cw * 2, ch * 2), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, cw * 2 - 1, ch * 2 - 1), r * 2, fill=255)
    m = m.resize((cw, ch), Image.LANCZOS)
    if vis < 0.99:
        m = m.point(lambda v: int(v * vis))
    fr.paste(pic, (int(cx - cw // 2), int(cy - ch // 2)), m)

    # 可选右上角圆形玻璃环框人像小窗（纯录屏无出镜时传 pip_src=None 自动隐藏）
    if pip_src is not None:
        pip_r = int(min(w, h) * 0.195 * s)
        pip_cx = int(cx + cw / 2 - pip_r * 0.36)
        pip_cy = int(cy - ch / 2 - pip_r * 0.14)
        draw_glass_rrect(fr, pip_cx, pip_cy, (pip_r + 10) * 2, (pip_r + 10) * 2, style, r=pip_r + 10,
                         overrides={"alpha": vis, "refract": 24.0, "rim": 1.35, "light": light})
        pw, ph = pip_src.size
        if pip_crop and len(pip_crop) == 4:
            box = (int(pw * pip_crop[0]), int(ph * pip_crop[1]), int(pw * pip_crop[2]), int(ph * pip_crop[3]))
        else:
            side = int(min(pw, ph) * 0.72)
            px0 = (pw - side) // 2
            py0 = int(ph * 0.18)
            box = (px0, py0, min(pw, px0 + side), min(ph, py0 + side))
        face = pip_src.crop(box).resize((pip_r * 2, pip_r * 2), Image.LANCZOS).convert("RGBA")
        cm = Image.new("L", (pip_r * 4, pip_r * 4), 0)
        ImageDraw.Draw(cm).ellipse((0, 0, pip_r * 4 - 1, pip_r * 4 - 1), fill=255)
        cm = cm.resize((pip_r * 2, pip_r * 2), Image.LANCZOS)
        if vis < 0.99:
            cm = cm.point(lambda v: int(v * vis))
        fr.paste(face, (pip_cx - pip_r, pip_cy - pip_r), cm)

    # 可选底部液态玻璃进度条
    if progress_total and progress_total > 0:
        bar_w, bar_h = min(int(w * 0.98), fr.width - 140), 54
        bar_cy = int(cy + ch / 2 + 88)
        draw_glass_rrect(fr, cx, bar_cy, bar_w, bar_h, style, overrides={"alpha": vis, "refract": 18.0, "rim": 1.1, "light": light})
        prog = clamp(t_global / progress_total)
        ov = Image.new("RGBA", (bar_w, bar_h), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        pad_l, pad_r, ty = 86, 86, bar_h // 2
        accent = tuple(style.get("colors", {}).get("accent", (245, 182, 58)))
        od.rounded_rectangle((pad_l, ty - 4, bar_w - pad_r, ty + 4), 4, fill=(255, 255, 255, int(75 * vis)))
        fx = int(lerp(pad_l + 8, bar_w - pad_r, prog))
        od.rounded_rectangle((pad_l, ty - 4, fx, ty + 4), 4, fill=(*accent, int(238 * vis)))
        od.ellipse((fx - 9, ty - 9, fx + 9, ty + 9), fill=(255, 255, 255, int(250 * vis)))
        ft = env.load_font(style["fonts"].get("en_big") or style["fonts"]["zh"], 21)
        fmt = lambda sec: f"{int(sec) // 60}:{int(sec) % 60:02d}"
        od.text((44, ty), fmt(t_global), font=ft, fill=(255, 255, 255, int(225 * vis)), anchor="mm")
        od.text((bar_w - 44, ty), fmt(progress_total), font=ft, fill=(255, 255, 255, int(190 * vis)), anchor="mm")
        fr.paste(ov, (int(cx - bar_w // 2), bar_cy - bar_h // 2), ov)


def draw_chapter(fr: Image.Image, title: str, sub: str, badge: str, lt: float, dur: float, t_global: float, style: dict) -> Image.Image:
    g = style.get("glass", {})
    fin = ease_out3(lt / g.get("chapter_in", 0.26))
    fout = ease_out3((dur - lt) / g.get("chapter_out", 0.34))
    e = fin * fout
    if e <= 0.01:
        return fr
    fr = defocus_bg(fr, e, dim=g.get("chapter_dim", 0.30))
    W, H = fr.size
    s = lerp(1.36, 1.0, spring(lt, 2.35, 0.55))
    base_size = int(min(W, H) * 0.20)
    cy_title = int(H * (0.39 if H >= W else 0.44))
    draw_glass_glyphs(fr, title, W / 2.0, cy_title, int(base_size * s), style, alpha=clamp(lt / 0.07) * fout, t_global=t_global)
    if sub and lt > 0.18:
        draw_capsule(fr, W / 2.0, cy_title + int(base_size * 0.86), sub, lt - 0.18, max(0.4, dur - 0.35), t_global, style, badge=badge)
    return fr


def _wrap_text(text: str, font, max_w: float) -> list[str]:
    """中英文混排按像素宽度自动折行。"""
    lines: list[str] = []
    for para in str(text).split("\n"):
        if not para:
            lines.append("")
            continue
        cur = ""
        for ch in para:
            if cur and font.getlength(cur + ch) > max_w:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        if cur:
            lines.append(cur)
    return lines or [""]


def _pick_vibrancy_ink(L: float, style: dict) -> tuple[tuple[int, int, int], tuple[int, int, int], int]:
    g = style.get("glass", {})
    colors = style.get("colors", {})
    thresh = g.get("vibrancy_threshold", 152)
    if L > thresh:
        return tuple(colors.get("ink_dark", (20, 24, 34))), (72, 78, 92), 0
    return (255, 255, 255), (210, 218, 232), 120


def draw_checklist(
    fr: Image.Image, cx: float, cy: float, items: list, lt: float, dur: float,
    t_global: float, style: dict, title: str = "", badge: str = "",
    w: int | None = None, size: int | None = None,
):
    """多行清单玻璃板：通透光学折射面板 + 随口播逐条高亮与打勾。"""
    if lt <= 0 or lt > dur or not items:
        return
    colors = style.get("colors", {})
    accent = tuple(colors.get("accent", (245, 182, 58)))
    size = int(size or 34)
    title_sz = int(size * 1.12)
    f_item = env.load_font(style["fonts"]["zh"], size)
    f_title = env.load_font(style["fonts"]["zh"], title_sz)
    f_bdg = env.load_font(style["fonts"].get("en_big") or style["fonts"]["zh"], int(size * 0.68))

    norm_items = []
    for i, it in enumerate(items):
        if isinstance(it, dict):
            norm_items.append({"text": str(it.get("text", "")), "at": float(it.get("at", 0.28 + i * 0.65))})
        else:
            norm_items.append({"text": str(it), "at": 0.28 + i * 0.65})

    max_txt_w = max((f_item.getlength(it["text"]) for it in norm_items), default=240.0)
    hdr_w = (f_title.getlength(title) + (96 if badge else 0)) if title else 0.0
    target_w = float(w or max(520.0, min(fr.width * 0.84, max(max_txt_w + 138.0, hdr_w + 84.0))))

    pad_x, pad_y = 38, 30
    row_h = int(size * 2.05)
    hdr_h = int(title_sz * 1.65) if (title or badge) else 0
    target_h = float(pad_y * 2 + hdr_h + len(norm_items) * row_h)

    in_e = spring(lt, 2.0, 0.64)
    out_e = ease_io3((lt - dur + 0.24) / 0.24)
    vis = clamp(lt / 0.08) * (1.0 - out_e)
    if vis <= 0.01:
        return

    s = lerp(0.86, 1.0, in_e) * lerp(1.0, 0.92, out_e)
    gw, gh = target_w * s, target_h * s
    dy_in = lerp(24.0, 0.0, ease_out3(lt / 0.26))
    cur_cy = cy + dy_in
    light = DEFAULT_LIGHT + 0.26 * math.sin(t_global * 1.3)
    L = draw_glass_rrect(
        fr, cx, cur_cy, gw, gh, style, r=min(34.0, gh / 2.0),
        overrides={"alpha": vis, "refract": 22.0, "blur": 3.4, "dim": 0.16, "rim": 1.18, "light": light},
    )

    ink, muted, sh_a = _pick_vibrancy_ink(L, style)
    # 2x 超采样绘制清单内容，确保勾选圆环与对勾边缘无锯齿
    ow, oh = int(target_w), int(target_h)
    ov2 = Image.new("RGBA", (ow * 2, oh * 2), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(ov2)
    f_item2 = env.load_font(style["fonts"]["zh"], size * 2)
    f_title2 = env.load_font(style["fonts"]["zh"], title_sz * 2)
    f_bdg2 = env.load_font(style["fonts"].get("en_big") or style["fonts"]["zh"], int(size * 0.68) * 2)

    y_cur = pad_y * 2
    if hdr_h > 0:
        hx = pad_x * 2
        hy = y_cur + int(title_sz * 0.92)
        if badge:
            bw = int(max(96, f_bdg2.getlength(badge) + 42))
            bh = int(size * 1.9)
            d2.rounded_rectangle((hx, hy - bh // 2, hx + bw, hy + bh // 2), radius=bh // 2, fill=(*accent, int(238 * vis)))
            d2.text((hx + bw / 2, hy - 1), badge, font=f_bdg2, fill=(18, 20, 28, int(255 * vis)), anchor="mm")
            hx += bw + 24
        if title:
            if sh_a:
                d2.text((hx, hy + 4), title, font=f_title2, fill=(10, 12, 20, int(sh_a * vis)), anchor="lm")
            d2.text((hx, hy), title, font=f_title2, fill=(*ink, int(250 * vis)), anchor="lm")
        div_y = y_cur + hdr_h * 2 - 14
        div_col = (255, 255, 255, int(48 * vis)) if L <= 152 else (20, 24, 34, int(45 * vis))
        d2.line((pad_x * 2, div_y, (ow - pad_x) * 2, div_y), fill=div_col, width=2)
        y_cur += hdr_h * 2

    # 判断当前最新亮起的条目，给其叠加柔和磨砂高亮底条
    active_idx = -1
    for i, it in enumerate(norm_items):
        if lt >= it["at"]:
            active_idx = i

    for i, it in enumerate(norm_items):
        ry = y_cur + i * row_h * 2 + row_h
        dt = lt - it["at"]
        checked = dt >= 0.0
        chk_p = spring(dt, 3.0, 0.55) if checked else 0.0
        row_op = lerp(0.36, 1.0, ease_out3(dt / 0.22)) if checked else 0.36

        if i == active_idx:
            hi_alpha = int(34 * ease_out3(dt / 0.22) * vis)
            hi_col = (*accent, hi_alpha)
            d2.rounded_rectangle(
                (pad_x * 2 - 18, ry - row_h + 12, (ow - pad_x) * 2 + 18, ry + row_h - 12),
                radius=24, fill=hi_col,
            )

        # 左侧圆形勾选徽标
        r_chk = int(size * 0.72)
        ccx = pad_x * 2 + r_chk + 4
        if checked:
            rs = max(4, int(r_chk * lerp(0.55, 1.0, chk_p)))
            d2.ellipse((ccx - rs, ry - rs, ccx + rs, ry + rs), fill=(*accent, int(245 * vis)))
            # 画利落对勾
            p1 = (ccx - rs * 0.42, ry + rs * 0.02)
            p2 = (ccx - rs * 0.10, ry + rs * 0.36)
            p3 = (ccx + rs * 0.46, ry - rs * 0.34)
            d2.line([p1, p2, p3], fill=(16, 18, 24, int(255 * vis)), width=max(4, int(rs * 0.26)), joint="curve")
        else:
            ring_col = (*muted, int(130 * vis))
            d2.ellipse((ccx - r_chk, ry - r_chk, ccx + r_chk, ry + r_chk), outline=ring_col, width=4)

        tx = ccx + r_chk + 28
        txt_col = ink if checked else muted
        a_txt = int(255 * row_op * vis)
        if sh_a and checked:
            d2.text((tx, ry + 4), it["text"], font=f_item2, fill=(10, 12, 20, int(sh_a * row_op * vis)), anchor="lm")
        d2.text((tx, ry), it["text"], font=f_item2, fill=(*txt_col, a_txt), anchor="lm")

    ov = ov2.resize((max(1, int(ow * s)), max(1, int(oh * s))), Image.LANCZOS)
    fr.paste(ov, (int(cx - ov.width / 2), int(cur_cy - ov.height / 2)), ov)


def draw_metric(
    fr: Image.Image, cx: float, cy: float, lt: float, dur: float, t_global: float, style: dict,
    label: str = "", from_val: float = 0.0, to_val: float = 100.0,
    prefix: str = "", suffix: str = "", decimals: int = 0,
    delta: str = "", sub: str = "", w: int | None = None,
    left: dict | None = None, right: dict | None = None, vs: str = "VS",
):
    """悬浮数字滚动卡 / 左右对比双玻璃卡（AI 实测与指标复盘专用）。"""
    if lt <= 0 or lt > dur:
        return
    colors = style.get("colors", {})
    accent = tuple(colors.get("accent", (245, 182, 58)))
    in_e = spring(lt, 2.1, 0.62)
    out_e = ease_io3((lt - dur + 0.24) / 0.24)
    vis = clamp(lt / 0.08) * (1.0 - out_e)
    if vis <= 0.01:
        return
    light = DEFAULT_LIGHT + 0.30 * math.sin(t_global * 1.5)

    # Mode B: 左右对比双玻璃卡（left & right）
    if left and right:
        total_w = float(w or min(fr.width * 0.84, 860.0))
        gap = 34.0
        card_w = (total_w - gap) / 2.0
        card_h = 228.0
        s_l = lerp(0.84, 1.0, in_e) * lerp(1.0, 0.92, out_e)
        lt_r = max(0.0, lt - 0.22)
        in_r = spring(lt_r, 2.2, 0.56)
        vis_r = clamp(lt_r / 0.08) * (1.0 - out_e)
        s_r = lerp(0.82, 1.0, in_r) * lerp(1.0, 0.92, out_e)

        cx_l = cx - (card_w + gap) / 2.0
        cx_r = cx + (card_w + gap) / 2.0

        def _render_half(hx: float, cfg: dict, sc: float, al: float, is_hi: bool):
            if al <= 0.01:
                return
            L = draw_glass_rrect(
                fr, hx, cy, card_w * sc, card_h * sc, style, r=30.0 * sc,
                overrides={"alpha": al, "refract": 22.0, "blur": 3.2, "dim": 0.16, "rim": 1.28 if is_hi else 1.05, "light": light},
            )
            ink, muted, sh_a = _pick_vibrancy_ink(L, style)
            ow, oh = int(card_w), int(card_h)
            ov2 = Image.new("RGBA", (ow * 2, oh * 2), (0, 0, 0, 0))
            d2 = ImageDraw.Draw(ov2)
            f_lbl2 = env.load_font(style["fonts"]["zh"], 60)
            f_val2 = env.load_font(style["fonts"].get("zh_heavy") or style["fonts"]["zh"], 136)
            f_sub2 = env.load_font(style["fonts"]["zh"], 48)
            val_col = accent if is_hi else ink
            if is_hi:
                d2.rounded_rectangle((6, 6, ow * 2 - 6, oh * 2 - 6), radius=58, outline=(*accent, int(190 * al)), width=6)
            d2.text((ow, 78), str(cfg.get("label", "")), font=f_lbl2, fill=(*muted, int(235 * al)), anchor="mm")
            vtxt = str(cfg.get("value", ""))
            if sh_a:
                d2.text((ow, 224), vtxt, font=f_val2, fill=(10, 12, 20, int(sh_a * al)), anchor="mm")
            d2.text((ow, 218), vtxt, font=f_val2, fill=(*val_col, int(255 * al)), anchor="mm")
            if cfg.get("sub"):
                d2.text((ow, 370), str(cfg["sub"]), font=f_sub2, fill=(*(accent if is_hi else muted), int(230 * al)), anchor="mm")
            ov = ov2.resize((max(1, int(ow * sc)), max(1, int(oh * sc))), Image.LANCZOS)
            fr.paste(ov, (int(hx - ov.width / 2), int(cy - ov.height / 2)), ov)

        _render_half(cx_l, left, s_l, vis, bool(left.get("highlight", False)))
        _render_half(cx_r, right, s_r, vis_r, bool(right.get("highlight", True)))

        # 中央悬浮琥珀 VS 圆形徽章
        if vs and vis_r > 0.05:
            vr = 38
            ov2 = Image.new("RGBA", (vr * 4 + 8, vr * 4 + 8), (0, 0, 0, 0))
            d2 = ImageDraw.Draw(ov2)
            c2 = vr * 2 + 4
            d2.ellipse((4, 4, vr * 4 + 4, vr * 4 + 4), fill=(*accent, int(248 * vis_r)), outline=(255, 255, 255, int(190 * vis_r)), width=5)
            f_vs2 = env.load_font(style["fonts"].get("en_big") or style["fonts"]["zh"], 54)
            d2.text((c2, c2 - 2), vs, font=f_vs2, fill=(16, 18, 24, int(255 * vis_r)), anchor="mm")
            ov = ov2.resize((vr * 2 + 4, vr * 2 + 4), Image.LANCZOS)
            fr.paste(ov, (int(cx - ov.width / 2), int(cy - ov.height / 2)), ov)
        return

    # Mode A: 单指标动态数字递增玻璃卡
    card_w = float(w or min(fr.width * 0.78, 620.0))
    card_h = 250.0 if sub else 210.0
    s = lerp(0.86, 1.0, in_e) * lerp(1.0, 0.92, out_e)
    dy_in = lerp(22.0, 0.0, ease_out3(lt / 0.24))
    cur_cy = cy + dy_in
    L = draw_glass_rrect(
        fr, cx, cur_cy, card_w * s, card_h * s, style, r=32.0 * s,
        overrides={"alpha": vis, "refract": 24.0, "blur": 3.2, "dim": 0.16, "rim": 1.24, "light": light},
    )
    ink, muted, sh_a = _pick_vibrancy_ink(L, style)
    ow, oh = int(card_w), int(card_h)
    ov2 = Image.new("RGBA", (ow * 2, oh * 2), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(ov2)
    f_lbl2 = env.load_font(style["fonts"]["zh"], 60)
    f_num2 = env.load_font(style["fonts"].get("en_big") or style["fonts"]["zh_heavy"], 168)
    f_suf2 = env.load_font(style["fonts"]["zh_heavy"], 120)
    f_sub2 = env.load_font(style["fonts"]["zh"], 48)
    f_del2 = env.load_font(style["fonts"]["zh"], 44)

    # 顶部标题 + 右上角变化量胶囊
    px = 68
    d2.text((px, 84), label, font=f_lbl2, fill=(*muted, int(240 * vis)), anchor="lm")
    if delta:
        dp = ease_out3((lt - 0.35) / 0.26)
        if dp > 0.02:
            dw = int(f_del2.getlength(delta) + 46)
            dh = 64
            dx1 = ow * 2 - px
            dx0 = dx1 - dw
            d2.rounded_rectangle((dx0, 84 - dh // 2, dx1, 84 + dh // 2), radius=dh // 2, fill=(*accent, int(235 * dp * vis)))
            d2.text(((dx0 + dx1) / 2, 83), delta, font=f_del2, fill=(16, 18, 24, int(255 * dp * vis)), anchor="mm")

    # 核心滚动递增数字
    roll_p = ease_out3((lt - 0.12) / min(1.05, max(0.45, dur * 0.42)))
    val = lerp(float(from_val), float(to_val), roll_p)
    num_str = f"{prefix}{val:,.{int(decimals)}f}" if int(decimals) > 0 else f"{prefix}{int(round(val)):,}"
    ny = 258 if sub else 274
    nw = f_num2.getlength(num_str)
    if sh_a:
        d2.text((px, ny + 5), num_str, font=f_num2, fill=(10, 12, 20, int(sh_a * vis)), anchor="lm")
    d2.text((px, ny), num_str, font=f_num2, fill=(*accent, int(255 * vis)), anchor="lm")
    if suffix:
        if sh_a:
            d2.text((px + nw + 12, ny + 22), suffix, font=f_suf2, fill=(10, 12, 20, int(sh_a * vis)), anchor="lm")
        d2.text((px + nw + 12, ny + 18), suffix, font=f_suf2, fill=(*accent, int(248 * vis)), anchor="lm")

    if sub:
        d2.text((px, 422), sub, font=f_sub2, fill=(*ink, int(232 * vis)), anchor="lm")

    ov = ov2.resize((max(1, int(ow * s)), max(1, int(oh * s))), Image.LANCZOS)
    fr.paste(ov, (int(cx - ov.width / 2), int(cur_cy - ov.height / 2)), ov)


def draw_quote(
    fr: Image.Image, cx: float, cy: float, text: str, lt: float, dur: float,
    t_global: float, style: dict, author: str = "", source: str = "",
    highlight: str = "", w: int | None = None, size: int | None = None,
):
    """评论 / 官方公告玻璃引用条：左侧琥珀竖条 + 来源角标 + 自动折行高亮正文。"""
    if lt <= 0 or lt > dur or not text:
        return
    colors = style.get("colors", {})
    accent = tuple(colors.get("accent", (245, 182, 58)))
    size = int(size or 36)
    f_body = env.load_font(style["fonts"]["zh"], size)
    card_w = float(w or min(fr.width * 0.84, 820.0))
    pad_l, pad_r, pad_y = 54, 42, 30
    inner_w = card_w - pad_l - pad_r
    lines = _wrap_text(text, f_body, inner_w)
    line_h = int(size * 1.52)
    meta_h = 54 if (author or source) else 0
    card_h = float(pad_y * 2 + meta_h + len(lines) * line_h + 6)

    in_e = spring(lt, 2.1, 0.66)
    out_e = ease_io3((lt - dur + 0.24) / 0.24)
    vis = clamp(lt / 0.08) * (1.0 - out_e)
    if vis <= 0.01:
        return

    s = lerp(0.90, 1.0, in_e) * lerp(1.0, 0.94, out_e)
    dy_in = lerp(26.0, 0.0, ease_out3(lt / 0.26))
    cur_cy = cy + dy_in
    light = DEFAULT_LIGHT + 0.22 * math.sin(t_global * 1.2)
    L = draw_glass_rrect(
        fr, cx, cur_cy, card_w * s, card_h * s, style, r=min(30.0, card_h / 2.0),
        overrides={"alpha": vis, "refract": 20.0, "blur": 3.4, "dim": 0.18, "rim": 1.15, "light": light},
    )
    ink, muted, sh_a = _pick_vibrancy_ink(L, style)
    ow, oh = int(card_w), int(card_h)
    ov2 = Image.new("RGBA", (ow * 2, oh * 2), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(ov2)

    # 左侧琥珀色发光竖条
    d2.rounded_rectangle((46, 52, 60, oh * 2 - 52), radius=7, fill=(*accent, int(245 * vis)))

    # 右上角柔和装饰引号
    f_q2 = env.load_font(style["fonts"].get("zh_heavy") or style["fonts"]["zh"], 148)
    d2.text((ow * 2 - 58, 34), "“", font=f_q2, fill=(*accent, int(55 * vis)), anchor="ra")

    f_auth2 = env.load_font(style["fonts"]["zh"], 54)
    f_src2 = env.load_font(style["fonts"]["zh"], 42)
    f_body2 = env.load_font(style["fonts"]["zh"], size * 2)

    tx0 = pad_l * 2
    y_cur = pad_y * 2
    if meta_h > 0:
        mx = tx0
        my = y_cur + 44
        if author:
            # 头像首字圆点
            ch0 = author.lstrip("@")[:1] or "评"
            d2.ellipse((mx, my - 28, mx + 56, my + 28), fill=(*accent, int(235 * vis)))
            d2.text((mx + 28, my - 1), ch0, font=f_src2, fill=(16, 18, 24, int(255 * vis)), anchor="mm")
            mx += 74
            d2.text((mx, my), author, font=f_auth2, fill=(*ink, int(245 * vis)), anchor="lm")
            mx += int(f_auth2.getlength(author)) + 24
        if source:
            sw_b = int(f_src2.getlength(source) + 38)
            pill_fill = (255, 255, 255, int(36 * vis)) if L <= 152 else (20, 24, 34, int(28 * vis))
            d2.rounded_rectangle((mx, my - 26, mx + sw_b, my + 26), radius=26, fill=pill_fill)
            d2.text((mx + sw_b / 2, my - 1), source, font=f_src2, fill=(*muted, int(235 * vis)), anchor="mm")
        y_cur += meta_h * 2 + 8

    # 正文逐行渲染（支持跨行 highlight 子串琥珀金高亮）
    hi_mask = [False] * len(text)
    if highlight:
        start_pos = 0
        while True:
            pos = text.find(highlight, start_pos)
            if pos < 0:
                break
            for k in range(pos, pos + len(highlight)):
                hi_mask[k] = True
            start_pos = pos + len(highlight)

    char_cursor = 0
    for li, line in enumerate(lines):
        # 跳过原始换行符对齐游标
        while char_cursor < len(text) and text[char_cursor] == "\n":
            char_cursor += 1
        ly = y_cur + li * line_h * 2 + int(size * 1.1)
        l_vis = ease_out3((lt - 0.14 - li * 0.08) / 0.24) * vis
        if l_vis > 0.01:
            cx_l = float(tx0)
            # 按相邻同色字符分块绘制，保留自然字距且支持跨行高亮
            run_txt = ""
            run_hi = False
            for offset, ch in enumerate(line):
                is_hi = hi_mask[char_cursor + offset] if (char_cursor + offset) < len(hi_mask) else False
                if run_txt and is_hi != run_hi:
                    col = accent if run_hi else ink
                    if sh_a:
                        d2.text((cx_l, ly + 4), run_txt, font=f_body2, fill=(10, 12, 20, int(sh_a * l_vis)), anchor="lm")
                    d2.text((cx_l, ly), run_txt, font=f_body2, fill=(*col, int(255 * l_vis)), anchor="lm")
                    cx_l += f_body2.getlength(run_txt)
                    run_txt = ch
                    run_hi = is_hi
                else:
                    if not run_txt:
                        run_hi = is_hi
                    run_txt += ch
            if run_txt:
                col = accent if run_hi else ink
                if sh_a:
                    d2.text((cx_l, ly + 4), run_txt, font=f_body2, fill=(10, 12, 20, int(sh_a * l_vis)), anchor="lm")
                d2.text((cx_l, ly), run_txt, font=f_body2, fill=(*col, int(255 * l_vis)), anchor="lm")
        char_cursor += len(line)

    ov = ov2.resize((max(1, int(ow * s)), max(1, int(oh * s))), Image.LANCZOS)
    fr.paste(ov, (int(cx - ov.width / 2), int(cur_cy - ov.height / 2)), ov)
