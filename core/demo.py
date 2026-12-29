#!/usr/bin/env python3
"""
零素材 3 秒一键自检演示：不需要任何口播原片，验证 wishcut 字体、液态玻璃折射、双水滴融合与玻璃大字全部正常！
用法：python3 core/demo.py --out /tmp/wishcut-demo [--preset wishcut-amber]
"""
import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent.parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))
from core import env, glass as G


def make_synthetic_bg(w: int = 1080, h: int = 1920) -> Image.Image:
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    x = np.linspace(0, 1, w, dtype=np.float32)[None, :]
    r = np.clip(45 + 90 * (1 - y) + 35 * np.sin(x * 5.0), 0, 255)
    g = np.clip(52 + 80 * (1 - y) + 25 * np.cos(y * 6.0) + 0.0 * x, 0, 255)
    b = np.clip(68 + 70 * (1 - y) + 40 * np.sin((x + y) * 4.0), 0, 255)
    bg = Image.fromarray(np.stack([r, g, b], axis=-1).astype(np.uint8), "RGB")
    d = ImageDraw.Draw(bg)
    # 画一个抽象人物剪影，方便肉眼看出光学玻璃折射弯曲效果
    d.ellipse((w * 0.30, h * 0.25, w * 0.70, h * 0.50), fill=(195, 152, 130))
    d.rounded_rectangle((w * 0.16, h * 0.50, w * 0.84, h * 0.98), radius=120, fill=(48, 52, 60))
    return bg


def main():
    ap = argparse.ArgumentParser(description="wishcut 零素材快速自检")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--preset", default="wishcut-amber")
    args = ap.parse_args()

    out_dir = Path(args.out).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    style = env.load_preset(args.preset)
    bg = make_synthetic_bg()

    # 7 张独立效果验证帧（覆盖原有 4 项 + 新增 3 大悬浮组件：清单板、数字/VS 指标卡、引用气泡）
    f1 = bg.copy()
    G.draw_capsule(f1, 540, 340, "wishcut · 得意黑液态玻璃胶囊", 1.2, 3.0, 1.2, style, badge="OK")

    f2 = bg.copy()
    f2 = G.defocus_bg(f2, 1.0, dim=0.35)
    broll = Image.new("RGB", (880, 560), (24, 28, 38))
    bd = ImageDraw.Draw(broll)
    bd.text((60, 220), "wishcut streaming multi-core OK", fill=(245, 182, 58), font=env.load_font(style["fonts"]["zh"], 44))
    G.draw_capsule(f2, 540, 355, "圆角玻璃录屏卡片", 1.5, 3.0, 1.5, style, badge="01")
    G.draw_card(f2, broll, 540, 760, 860, 560, 1.5, 3.0, 1.5, style, pip_src=bg, progress_total=10.0)

    f3 = bg.copy()
    G.draw_droplet_merge(f3, "离线粗剪", "视觉包装", "双 Skill 丝滑融合成片", 1480, 2.0, 3.2, 2.0, style)

    f4 = G.draw_chapter(bg.copy(), "许愿成片", "寒蝉重字 × 得意黑原版", "02", 1.0, 2.8, 1.0, style)

    f5 = bg.copy()
    G.draw_checklist(
        f5, 540, 1240,
        [
            {"text": "挑高频真痛点，不自嗨", "at": 0.3},
            {"text": "AI 辅助 2 天跑出 MVP", "at": 0.9},
            {"text": "把过程拍成真实内容复利", "at": 1.6},
        ],
        1.25, 4.0, 1.25, style, title="一人公司核心 3 步", badge="LIST", w=840,
    )

    f6 = bg.copy()
    G.draw_metric(
        f6, 540, 440, 1.8, 3.6, 1.8, style,
        label="单期剪辑耗时下降", from_val=0, to_val=78, suffix="%",
        delta="6.5h → 1.4h", sub="离线粗剪 + 代码动效复用", w=760,
    )
    G.draw_metric(
        f6, 540, 1340, 1.8, 3.6, 1.8, style, w=860, vs="VS",
        left={"label": "过去手动", "value": "6.5h", "sub": "逐帧 K 关键帧"},
        right={"label": "AI 流水线", "value": "1.4h", "sub": "提效 78%", "highlight": True},
    )

    f7 = bg.copy()
    G.draw_quote(
        f7, 540, 1280,
        "这套液态玻璃加暗夜标注，既保住了真人情绪，关键信息密度又直接拉满！",
        1.6, 3.8, 1.6, style,
        author="@硬核观众", source="B站热评", highlight="信息密度又直接拉满", w=860,
    )

    sw, sh = 360, 640
    frames = (f1, f2, f3, f4, f5, f6, f7)
    cols = 4
    rows = 2
    sheet = Image.new("RGB", (sw * cols, sh * rows), (10, 12, 18))
    for i, im in enumerate(frames):
        r, c = divmod(i, cols)
        sheet.paste(im.resize((sw, sh), Image.LANCZOS), (c * sw, r * sh))
    out_img = out_dir / "demo_sheet.jpg"
    sheet.save(out_img, quality=92)
    print(f"自检成功！请查看：{out_img}")


if __name__ == "__main__":
    main()
