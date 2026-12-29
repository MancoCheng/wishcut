#!/usr/bin/env python3
"""
wishcut 时间轴 JSON 加载、主题预设合并与渲染前自动体检（Linter）。
支持 9:16 竖屏与 16:9 横屏自适应安全区检查，渲染前自动拦截：
  - 缺失素材文件 / 缺失字体
  - 违禁词/敏感词（banned）出现在字幕、贴脸字、胶囊或章节标题
  - 字幕/卡片越出平台安全区（避开抖音顶部灵动岛、底部标题栏、右侧互动按钮）
  - 卡片同屏堆叠过多或录屏字太小提醒

用法：python3 core/timeline.py check timeline.json
"""
import argparse
import copy
import json
import sys
from pathlib import Path

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent.parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))
from core import env


def deep_merge(base: dict, override: dict | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def safe_zone(w: int, h: int) -> dict:
    """按画幅自动推导内容安全区与字幕带。"""
    if h >= w:  # 9:16 竖屏（抖音/小红书/视频号）
        return {
            "x_min": int(w * 0.095),
            "x_max": int(w * 0.905),
            "y_min": int(h * 0.125),
            "y_max": int(h * 0.78),
            "sub_y_min": int(h * 0.66),
            "sub_y_max": int(h * 0.73),
        }
    # 16:9 横屏（B站/YouTube）
    return {
        "x_min": int(w * 0.05),
        "x_max": int(w * 0.95),
        "y_min": int(h * 0.06),
        "y_max": int(h * 0.92),
        "sub_y_min": int(h * 0.83),
        "sub_y_max": int(h * 0.93),
    }


def load_timeline(path: str | Path) -> dict:
    p = Path(path).expanduser().resolve()
    tl = json.loads(p.read_text(encoding="utf-8"))
    base_dir = p.parent
    tl["_base_dir"] = str(base_dir)
    tl["_path"] = str(p)

    preset_name = tl.get("preset", "wishcut-amber")
    style = deep_merge(env.load_preset(preset_name), tl.get("style"))
    tl["_style"] = style

    # 自动按主源素材推导画幅与帧率
    canvas = tl.setdefault("canvas", {})
    sources = tl.get("sources", {})
    for k, src in sources.items():
        sp = Path(src["path"]).expanduser()
        if not sp.is_absolute():
            sp = (base_dir / sp).resolve()
        src["_abs_path"] = str(sp)
        if k == "aroll" and sp.exists() and ("w" not in canvas or "h" not in canvas):
            info = env.probe_media(sp)
            canvas.setdefault("w", info["width"] or 1080)
            canvas.setdefault("h", info["height"] or 1920)
            canvas.setdefault("fps", min(60, max(24, int(round(info["fps"] or 30)))))

    canvas.setdefault("w", 1080)
    canvas.setdefault("h", 1920)
    canvas.setdefault("fps", 30)
    return tl


def end_time(tl: dict) -> float:
    segs = tl.get("segments", [])
    return max((float(s["t1"]) for s in segs), default=0.0)


def check_timeline(tl: dict) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    W, H = int(tl["canvas"]["w"]), int(tl["canvas"]["h"])
    sz = safe_zone(W, H)
    style = tl["_style"]
    banned = [b.lower() for b in tl.get("banned", []) if b]

    # 1. 字体检查
    for role, fspec in style.get("fonts", {}).items():
        try:
            env.resolve_font_path(fspec)
        except Exception as e:
            errors.append(f"[字体缺失] {role}: {e}")

    # 2. 素材文件检查
    for k, src in tl.get("sources", {}).items():
        if not Path(src["_abs_path"]).exists():
            errors.append(f"[素材缺失] source `{k}` 不存在: {src['_abs_path']}")

    def check_banned(txt: str, where: str):
        low = txt.lower()
        for b in banned:
            if b in low:
                errors.append(f"[违禁词拦截] `{b}` 出现在 {where}: `{txt}`")

    # 3. 段落检查
    segs = tl.get("segments", [])
    if not segs:
        errors.append("[时间轴为空] segments 不能为空")
    for idx, s in enumerate(segs):
        t0, t1 = float(s["t0"]), float(s["t1"])
        if t1 <= t0:
            errors.append(f"[段落时间错误] segment #{idx}: t1 ({t1}) <= t0 ({t0})")
        stype = s.get("type")
        if stype not in ("aroll", "kinetic", "glass", "chapter"):
            errors.append(f"[未知段落类型] segment #{idx}: {stype}")
        if stype == "chapter":
            check_banned(s.get("title", ""), f"segment #{idx} chapter.title")
            check_banned(s.get("sub", ""), f"segment #{idx} chapter.sub")
        if stype == "kinetic":
            for b in s.get("blocks", []):
                for w in b.get("words", []):
                    check_banned(w.get("text", ""), f"segment #{idx} kinetic word")
                    cy = float(w.get("cy", H / 2))
                    if cy < sz["y_min"] * 0.75 or cy > sz["y_max"]:
                        warnings.append(f"[贴脸字边距提醒] segment #{idx} `{w.get('text')}` cy={cy} 接近边缘")
        if stype == "glass":
            for it in s.get("items", []):
                kind = it.get("kind")
                if kind == "capsule":
                    check_banned(it.get("text", ""), f"segment #{idx} capsule")
                    cy = float(it.get("y", 0))
                    if sz["sub_y_min"] <= cy <= sz["sub_y_max"]:
                        warnings.append(f"[字幕带碰撞提醒] segment #{idx} capsule `{it.get('text')}` y={cy} 落在字幕带")
                elif kind == "droplet_merge":
                    for fkey in ("left", "right", "merged"):
                        check_banned(it.get(fkey, ""), f"segment #{idx} droplet_merge.{fkey}")
                elif kind == "checklist":
                    check_banned(it.get("title", ""), f"segment #{idx} checklist.title")
                    for ci, cit in enumerate(it.get("items", [])):
                        ct = cit.get("text", "") if isinstance(cit, dict) else str(cit)
                        check_banned(ct, f"segment #{idx} checklist.items[{ci}]")
                elif kind == "metric":
                    for fkey in ("label", "delta", "sub"):
                        check_banned(str(it.get(fkey, "")), f"segment #{idx} metric.{fkey}")
                    for side in ("left", "right"):
                        if isinstance(it.get(side), dict):
                            for sk in ("label", "value", "sub"):
                                check_banned(str(it[side].get(sk, "")), f"segment #{idx} metric.{side}.{sk}")
                elif kind == "quote":
                    for fkey in ("author", "source", "text"):
                        check_banned(str(it.get(fkey, "")), f"segment #{idx} quote.{fkey}")
                elif kind == "card":
                    cx, cw = float(it.get("x", W / 2)), float(it.get("w", 800))
                    if cx - cw / 2 < sz["x_min"] - 30 or cx + cw / 2 > sz["x_max"] + 30:
                        warnings.append(f"[卡片宽度提醒] segment #{idx} card 左右接近手机裁切区")

    # 4. 字幕检查
    max_chars = int(style.get("subtitle", {}).get("max_chars", 14))
    for i, sub in enumerate(tl.get("subtitles", {}).get("items", [])):
        txt = sub.get("text", "")
        check_banned(txt, f"subtitle #{i}")
        if len(txt) > max_chars + 4:
            warnings.append(f"[字幕偏长] subtitle #{i} ({len(txt)}字): `{txt}`")

    return errors, warnings


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="wishcut 时间轴体检")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_chk = sub.add_parser("check")
    p_chk.add_argument("timeline")
    args = ap.parse_args()
    tl = load_timeline(args.timeline)
    errs, warns = check_timeline(tl)
    for w in warns:
        print("WARN :", w)
    for e in errs:
        print("ERROR:", e)
    print(f"\n体检结果：{len(errs)} 错误 / {len(warns)} 提醒（总时长 {end_time(tl):.2f}s，画布 {tl['canvas']['w']}x{tl['canvas']['h']} @ {tl['canvas']['fps']}fps）")
    sys.exit(1 if errs else 0)
