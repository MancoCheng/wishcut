---
name: wishcut-talking-head
description: >-
  口播高级视觉包装 Skill：把粗剪好的口播视频（9:16 竖屏或 16:9 横屏）包装成带光学折射液态玻璃、
  MediaPipe 发丝遮挡贴脸逐词大字、关键词弹簧急推与甩镜动态模糊、圆角录屏卡片与圆形人像小窗、
  音效峰值对齐和人声压低配乐的成片，采用流式分段多核并行渲染与四关防返工流程。
  当用户说「液态玻璃包装」「口播加动效」「贴脸字幕躲头发后面」「AI 自动包装口播」「wishcut 包装」时触发。
---

# wishcut-talking-head｜口播液态玻璃与贴脸运镜包装 Skill

把任意一条粗剪好的口播视频（无论来自 `wishcut-roughcut` 还是剪映/PR 导出），包装成高质感、节奏紧、防翻车、多核极速渲染的成品视频。

> 所有脚本位于 `<WISHCUT>/core/`，主题预设位于 `<WISHCUT>/presets/`（默认 `wishcut-amber`：寒蝉端黑体 · 窄黑 + 琥珀金；内置备选 `wishcut-cobalt` 科技蓝；支持任意自定义主题 JSON，零硬编码）。

---

## 三条铁律（少烧 Token、不返工）

1. **只认参数，不认形容词**：用户说“高级一点”“动感一点”，落成具体主题预设、版式类型、字号与时间点，不靠盲猜重渲。
2. **四关防返工**：`分镜方案` → `timeline.py check 自动体检` → `静帧总览 (--stills --guides --sheet)` → `局部样片 (--range 0 20)` → `全片多核渲染`。**未经静帧确认，严禁直接出全片。**
3. **四版式严格分工（一类信息一种材质，不混用）**：
   - **A（`kinetic`）**：开场前 10 秒钩子、态度金句、结尾拉升 → 贴脸逐词大字 + 发丝遮挡 + 关键词甩镜（此段自动隐藏底部字幕）。
   - **B（`glass` 胶囊 / `droplet_merge` 双水滴融合）**：操作动作、概念对比、关键词演进 → 光学折射液态玻璃。同屏不超过 1 组玻璃元素。
   - **C（`glass` `defocus` + `card`）**：演示真实录屏、结果证据 → 口播背景失焦 + 玻璃边框圆角卡片（局部裁切保证正文可读，可选右上角圆形人像 `pip: true` 与底部玻璃进度条 `progress: true`；纯录屏无真人出镜时自动设 `pip: false`）。
   - **T（`chapter`）**：大段切换（全片 3–6 次） → 失焦压暗 + 真折射玻璃大字 + 副标题胶囊，随口播原速推进不定格。

---

## 标准 6 步流程

### 1. 环境与素材确认
运行 `python3 <WISHCUT>/core/env.py` 确认环境与推荐核数。问清 4 件事：
- 粗剪口播视频路径（如无词级 `words.json`，先调 `core/transcribe.py` 补出）；
- 需要塞进卡片的真实录屏 / 截图素材；
- 喜欢的主题预设（默认 `wishcut-amber`，或自定义字体/主色）；
- **不能上屏的敏感词/违禁词**（账号、URL、客户名、前公司名），写入 `timeline.json` 的 `"banned": [...]`。

### 2. 排分镜表并写 `timeline.json`
参照 `<WISHCUT>/examples/timeline-example.json` 写出时间轴 JSON（支持 9:16 竖屏与 16:9 横屏，未填 `canvas` 时自动继承 `aroll` 分辨率与帧率）。

- 如需「贴脸大字躲在头发后面」：把关键重字的 `"behind": true`，且通过 `moves[].cam` 将人物微沉（竖屏 `cy ≈ H * 0.43`），让大字上 75% 矗立头顶、下 25% 精准藏进发丝后面；并在时间轴写入 `"mask_model": "/path/to/selfie_multiclass_256x256.tflite"`（未装 `mediapipe` 或无模型时自动优雅降级为前景字，不报错）。

### 3. 跑渲染前自动体检（0 秒拦截低级翻车）

```bash
python3 <WISHCUT>/core/timeline.py check "<project>/timeline.json"
```

退出码非 0 必须先修完错误（缺素材、缺字体、触发 `banned` 违禁词、时间区间非法），再往下走。

### 4. 先出带安全线的静帧总览（几秒确认构图）

```bash
python3 <WISHCUT>/core/composer.py "<project>/timeline.json" \
  --stills "1.15 2.45 5.20 8.80 11.80" \
  --guides --sheet \
  --stills-dir "<project>/stills/v1"
```

打开 `<project>/stills/v1/stills_sheet.jpg` 逐帧复核：
- 红框内无裁字、无挡嘴；
- 黄带（字幕带）内不放卡片和玻璃胶囊；
- 录屏卡片正文字体清晰不裁边；
- 亮底深字 / 暗底白字对比度清晰。

### 5. 出局部样片验动态手感（只渲 15–30 秒）

```bash
python3 <WISHCUT>/core/composer.py "<project>/timeline.json" \
  --range 0 15 \
  --out "<project>/output/sample_v1.mp4"
```

### 6. 全片流式多核并行渲染 & 按段修改

```bash
# 全片自动按本机 CPU/内存分配安全核数，流式分块渲染 + 无损拼接 + 音效峰值对齐与人声压低混音
python3 <WISHCUT>/core/composer.py "<project>/timeline.json" \
  --out "<project>/output/final_v1.mp4"
```

**收到用户修改意见时**：
- 要求按「时间点 + 问题 + 预期效果」整理确认表（如 `0:18.2 卡片字太小 → 放大裁切区域`）；
- 先只重出改动时刻的静帧确认；
- 再用 `--range t0 t1` 仅重渲改动段，严禁为一处小改整片瞎返工；
- 每次交付递增版本号（`final_v1.mp4`、`final_v2.mp4`），不覆盖旧版。

---

## 音效与配乐规范
- 音效与配乐由用户自备（推荐 CC0 或已购商用曲库）。
- 放音乐前先检测高潮推起点，让鼓点/副歌精确对准全片最燃金句：
  ```bash
  python3 <WISHCUT>/core/audio.py swells "<bgm.mp3>"
  ```
- 在 `timeline.json` 的 `sfx` 与 `music` 字段填好路径与时间点，`composer.py` 会在封装时自动完成波形峰值对齐与人声段自动压低（ducking）。
