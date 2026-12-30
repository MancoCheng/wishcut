---
name: wishcut-beat-4corner
description: >-
  旅行四角抠像定格卡点 Skill：复刻「主镜头推镜定格 3D 抠像 + 四角 4/8/16 拍循环卡点定格」
  的旅行/高光短视频手法，支持 9:16、16:9 与 3:4，跨平台兼容 macOS / Windows / Linux，
  自动处理任意帧率、10-bit HDR 还原、光流变速与单镜头校色。当用户需要制作或微调旅行四角抠像定格卡点视频时使用。
---

# wishcut-beat-4corner

脚本在 `<WISHCUT>/core/`，示例在 `<WISHCUT>/examples/beat-4corner-example.json`。素材与产出只写用户项目目录。

## 1. 环境与节拍

1. 运行 `python3 <WISHCUT>/core/env.py`（Windows 用 `python`）；若 `cutout_backend` 为 `"none"`，执行 `pip install "rembg[cpu]"`。
2. 分析用户提供的音频或参考视频（长歌加 `--start`）：

```bash
python3 <WISHCUT>/core/beats.py "<bgm_or_video>" --slots 16
```

- 独立场景 ≥ 16 用 `--slots 16`，8–15 用 `8`，4–7 用 `4`。
- 无音频或需发平台挂原声时，先问是否提供音频，否则沿用示例节奏（`142.86 BPM / 3.347s / 10.133s`）并加 `--mute`。

## 2. 抽帧选片

```bash
# 目录总览（sheet_*.jpg 带 #01 编号）
python3 <WISHCUT>/core/scout.py "<footage_dir>" --out "<work>/scout"

# 单个动作/长镜头密抽（每格带秒数）
python3 <WISHCUT>/core/scout.py --clip "<clip.mp4>" --out "<work>/peak" --count 10
```

选片规则：
1. 按视觉场景去重，不按文件名去重。
2. 相邻格拉开昼夜、冷暖与景别反差。
3. 压轴 4 格（每角末拍）核查定格点（`ss + slot_step`）锐利无拖影、无闭眼与遮挡。

## 3. 主镜头与抠像

9:16 优先中远景全身避免遮挡下排；手指或发丝易粘背景时先扫候选帧：

```bash
python3 <WISHCUT>/core/cutout.py --scan "<hero.mp4>" \
  --times 3.75,3.90,4.05,4.25,4.40 --out "<work>/scan" --aspect 9:16
```

看 `cutout_scan.jpg` 选最干净的时间点填入 `hero.src_end`。

## 4. 渲染

参照 `<WISHCUT>/examples/beat-4corner-example.json` 与 [references/schema.md](references/schema.md) 编写 `project.json`：

```bash
# 快速预览（跳过光流）
python3 <WISHCUT>/core/beat_4corner.py "<work>/project.json" --fast

# 正式渲染（静音对齐版加 --mute）
python3 <WISHCUT>/core/beat_4corner.py "<work>/project.json"
```

## 5. 质检与微调

核查自动产出的 `<work>/qc/qc_beats.jpg`（`TL1..BR4`）与 `<work>/qc/qc_final.png`：
- **构图与遮挡**：无黑帧、无 HDR 发灰、无模糊定格；前景遮脸时设 `"crop": "lift_face"`、`crop_x`/`crop_y`/`zoom` 或换位。
- **单镜头校色**：起雾、隔窗发灰或偏黄的单格加 `"grade"`（`dehaze_mist` / `clean_coastal` / `dehaze_glass` / `crisp_snow` / `bright_clouds`）。
- **切 `16:9` 横屏**：除改 `aspect` 外，竖拍主镜头需降 `hero.zoom_end`（如 `1.0`）并抬高 `hero.center_start`（如 `[0.5, 0.37]` → `[0.5, 0.585]`）防人头贴底，再调竖拍角落格 `crop_y`/`zoom`。

主镜头与抠像按参数缓存，后续微调只改 `project.json` 重跑即可。
