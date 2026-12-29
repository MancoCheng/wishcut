---
name: wishcut-motion-liquid-glass
description: >-
  口播液态玻璃动效包装 Skill：为粗剪后的横/竖屏口播添加光学折射液态玻璃、MediaPipe 发丝遮挡贴脸大字、
  关键词弹簧急推与甩镜、圆角录屏卡片与圆形人像小窗、音效峰值对齐和人声压低配乐，
  支持静帧先行预览与流式多核分段渲染。当用户需要给口播做液态玻璃动效包装或贴脸运镜时使用。
---

# wishcut-motion-liquid-glass

口播**液态玻璃风格**动效包装 Skill（`wishcut-motion-*` 动效系列之一）。脚本在 `<WISHCUT>/core/`，预设在 `<WISHCUT>/presets/`（默认 `wishcut-amber`，备选 `wishcut-cobalt`，也可自定义 JSON）。

## 工具箱原则（兜住下限，不锁死创意）

- 本 Skill 固化的是**底层光学渲染引擎、安全区护栏与静帧先行工作流**，而不是单一死模板。字体、主色、字号与镜头节奏均可通过自定义预设自由调整。
- 当用户需要预设之外的新视觉效果（如自定义玻璃形状、多水滴融合路径或数据对比卡）时，可直接复用底层 `core/glass.py` 的 `draw_glass_field`、`smin`、`draw_glass_glyphs` 扩展渲染逻辑，先出静帧对照确认，再接入渲染。

## 四类版式分工

- **A（`kinetic`）**：开场钩子、金句与情绪节点。贴脸逐词大字（重字用 `zh_heavy` 寒蝉端黑）+ 发丝遮挡 + 关键词甩镜，该段隐藏底部字幕。
- **B（`glass` 悬浮轻组件）**：不遮挡真人表情的通透信息叠层，同屏建议保留 1 组：
  - `capsule` / `droplet_merge`：单条玻璃胶囊 / 双水滴拉丝融合
  - `checklist`：多行清单玻璃板（随口播逐条高亮并弹勾）
  - `metric`：悬浮动态数字滚动卡（`from_val` → `to_val` + `delta`）或左右双卡对比（`left` + `right` + `vs`）
  - `quote`：评论 / 官方公告玻璃引用条（左侧琥珀竖条 + 来源角标 + 关键词琥珀高亮）
- **C（`glass`：`defocus` + `card`）**：演示真实录屏或截图。局部裁切保证正文可读，按需开右上角人像小窗（`pip: true`，无真人画面设 `false`）与底部进度条（`progress: true`）。
- **T（`chapter`）**：大段切换（全片 3–6 次）。失焦压暗 + 玻璃大字 + 副标题胶囊，随口播原速推进。

## 标准流程

### 1. 确认素材与配置
- 运行 `python3 <WISHCUT>/core/env.py` 检查环境。
- 明确口播底片（缺词级时间戳时先跑 `core/transcribe.py`）、录屏素材、主题预设，以及需屏蔽的敏感词（写入 `timeline.json` 的 `"banned"`）。

### 2. 编排分镜并生成 `timeline.json`
参考 `<WISHCUT>/examples/timeline-example.json` 编写时间轴（未填 `canvas` 时自动匹配 `aroll` 分辨率与帧率）。
- 启用发丝遮挡时，将重字设为 `"behind": true`，并配置 `"mask_model"` 路径（未装 `mediapipe` 或无模型时自动渲染前景字）。

### 3. 体检时间轴

```bash
python3 <WISHCUT>/core/timeline.py check "<project>/timeline.json"
```

先修正所有报错（缺文件、缺字体、敏感词命中、区间非法）再渲染。

### 4. 先出带安全线的静帧总览

```bash
python3 <WISHCUT>/core/composer.py "<project>/timeline.json" \
  --stills "1.15 2.45 5.20 8.80 11.80" \
  --guides --sheet \
  --stills-dir "<project>/stills/v1"
```

查看 `stills_sheet.jpg` 确认：文字与卡片在红框安全区内、黄带字幕区无遮挡、录屏正文清晰可读。

### 5. 局部样片验证动态

```bash
python3 <WISHCUT>/core/composer.py "<project>/timeline.json" \
  --range 0 15 --out "<project>/output/sample_v1.mp4"
```

### 6. 全片渲染与局部修改

```bash
python3 <WISHCUT>/core/composer.py "<project>/timeline.json" \
  --out "<project>/output/final_v1.mp4"
```

- **配乐与音效**：由用户自备合法授权音频；可用 `python3 <WISHCUT>/core/audio.py swells "<bgm.mp3>"` 定位音乐推起点，写入 `timeline.json` 的 `sfx` 与 `music` 字段即可自动峰值对齐与人声压低。
- **修改方式**：按「时间点 + 问题 + 调整方向」确认后，先出改动处静帧，再用 `--range t0 t1` 重渲对应片段，版本号递增交付（`final_v2.mp4`）。
