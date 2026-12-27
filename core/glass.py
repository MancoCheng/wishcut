"""
光学液态玻璃（Optical Liquid Glass）渲染引擎。
材质建模参考 Apple HIG / WWDC25 "Meet Liquid Glass" 与 MIT 开源项目 Hchen1218/alexcut：
- SDF 有符号距离场 + 圆弧厚度曲线边缘折射 + 外缘轻微 RGB 色散
- 背后实时亮度自适应 vibrancy（亮底深字、暗底白字）
- 双弹簧液滴生长、smin 双水滴平滑拉丝融合、玻璃大字折射、圆角玻璃边框录屏卡 + 圆形人像小窗 + 进度条
- 所有字体均从 style 动态读取，杜绝 Python 默认参数绑定 Bug。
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
