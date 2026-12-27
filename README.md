# wishcut · 许愿剪

> **江慢成（Manco）开源的 AI 许愿式视频剪辑 Skill 套件** — 把原始口播丢进 AI 工具，一句话许愿，全离线粗剪 + 剪映工程逃生舱 + 光学液态玻璃 + 发丝遮挡贴脸运镜，多核并行一两分钟出成片。

兼容所有支持 Agent Skills 协议的本地 AI 工具（**Antigravity / Codex / Claude Code / Cursor** 等），支持 **macOS / Windows / Linux** 跨平台自动降级。

---

## 为什么做 `wishcut`？

市面上的 AI 剪辑工具通常卡在三个痛点上：
1. **只做包装不做粗剪**，或者只做粗剪不做高级动效，全链路断层；
2. **黑盒出片改不动**：剪坏一秒要么从头再让 AI 猜，要么烧掉一大把 Token；
3. **像素级动效渲染慢到怀疑人生**：单核 Python 逐帧跑 3 分钟视频要干等 20–30 分钟。

`wishcut` 把整套口播生产链路拆成 **两个松耦合、可单用可串联的独立 Skill** + 一套**流式多核并行引擎**：

```text
wishcut/
├── core/                         # 共用跨平台底层引擎（单/双轨音频、离线转写、光学液态玻璃、发丝遮罩、多核合成）
├── presets/                      # 零硬编码主题预设（默认 wishcut-amber 琥珀金 / wishcut-cobalt 科技蓝）
├── assets/fonts/                 # 内置 SIL OFL 1.1 免费可商用开源字体（寒蝉端黑体·窄黑 & Anton）
├── examples/                     # 可直接参考的时间轴 JSON 示例
└── skills/
    ├── wishcut-roughcut/         # Skill 1：全离线口播粗剪 + 单/双轨自动路由 + 剪映/FCP/达芬奇 FCPXML 导出
    ├── wishcut-talking-head/     # Skill 2：光学液态玻璃 + MediaPipe 发丝遮挡贴脸字 + 甩镜 + 四关防返工
    └── (roadmap) wishcut-beat-clone/  # 下一期规划：抖音高赞炫酷/旅行 16 拍卡点复刻
```

### 核心特性一览
- **自动识别设备，绝不写死硬件**：单轨直录（Pocket 3 / 手机直收）自动跳过对齐；双轨外录（手机 + 大疆 Mic 独立 WAV）自动执行 ±120s 宽范围互相关毫秒级对齐并无损合轨。
- **100% 本地离线转写，零云端费用**：Apple Silicon 自动走 `mlx-whisper`，Windows / Linux / Intel Mac 自动路由 `faster-whisper` / `SenseVoice ONNX` / `whisper.cpp`。
- **随时留有「剪映逃生舱」**：只用 `wishcut-roughcut` 就能几秒吐出标准分段 `.fcpxml`（1.9）+ `.srt`，直接拖进剪映专业版、Final Cut Pro 或达芬奇人工精修。
- **真·光学液态玻璃 + 发丝级景深遮挡**：基于 SDF 距离场与圆弧厚度曲线做实时像素折射、外缘轻微 RGB 色散、背后亮度自适应 vibrancy 与双水滴 `smin` 拉丝融合；MediaPipe 发丝抠图内置**跳剪切镜帧差重置**，消除硬切残影鬼影。
- **流式多核并行加速（10× 提速、低内存）**：按 CPU 核数与内存自动分配安全进程数，流式分块渲染 + 无损拼接；在 Apple M4 Pro 上实测 1080×1920 满载光学液态玻璃 + 贴脸运镜可达 **30–40 fps（快于实时播放）**。
- **四关防返工工作流**：`timeline.py check` 体检安全区/违禁词 → 几秒出带红黄安全线的静帧总览 → 局部 15–30 秒样片 → 全片渲染，改哪里只重渲哪几秒。

---

## 快速上手（3 分钟验证）

### 1. 克隆仓库并安装依赖

```bash
git clone https://github.com/MancoCheng/wishcut.git
cd wishcut

# 安装系统依赖 FFmpeg
# macOS:   brew install ffmpeg
# Windows: winget install Gyan.FFmpeg
# Linux:   sudo apt install ffmpeg

# 安装极简核心 Python 依赖（numpy + Pillow + scipy）
pip3 install -r requirements.txt
```

### 2. 检查环境 + 零素材 3 秒自检

```bash
# 查看本机硬件、推荐并发数与可用离线模块
python3 core/env.py

# 不需要任何视频素材，3 秒跑出 4 场景液态玻璃自检拼图
python3 core/demo.py --out ./tmp/wishcut-demo
```

打开 `./tmp/wishcut-demo/demo_sheet.jpg`，看到液态玻璃胶囊、圆角录屏卡片、双水滴融合与 `许愿成片` 光学玻璃大字，即代表引擎完全就绪。

### 3. 安装到你的 AI Agent 工具

将 `skills/` 下的两个子 Skill 链接（或复制）到你使用的 Agent 工具的 skills 目录：

```bash
# 通用 Agent Skills 目录（Antigravity / OpenCode 等）
mkdir -p ~/.agents/skills
ln -s "$(pwd)/skills/wishcut-roughcut" ~/.agents/skills/wishcut-roughcut
ln -s "$(pwd)/skills/wishcut-talking-head" ~/.agents/skills/wishcut-talking-head

# Codex CLI / App
mkdir -p ~/.codex/skills
ln -s "$(pwd)/skills/wishcut-roughcut" ~/.codex/skills/wishcut-roughcut
ln -s "$(pwd)/skills/wishcut-talking-head" ~/.codex/skills/wishcut-talking-head
```

### 4. 可选进阶模块（按需安装，未装也能正常运行）

- **发丝抠图（贴脸大字藏在头发后面）**：
  ```bash
  pip3 install mediapipe
  mkdir -p models
  curl -L -o models/selfie_multiclass_256x256.tflite \
    https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_multiclass_256x256/float32/latest/selfie_multiclass_256x256.tflite
  ```
- **全离线语音转写（按你的设备任选其一）**：
  - Apple Silicon Mac：`pip3 install mlx-whisper opencc-python-reimplemented`
  - Windows / Linux / Intel Mac：`pip3 install faster-whisper opencc-python-reimplemented`

---

## 在 AI 对话里怎么“许愿”？

- **只想省粗剪时间、导出进剪映微调**：
  > 「用 `wishcut-roughcut` 帮我把 `~/Videos/口播原片.mp4` 删掉口误、重说和长停顿，导出剪映工程 `.fcpxml` 和字幕。」
- **口播粗剪 + 液态玻璃高级包装一条龙**：
  > 「先用 `wishcut-roughcut` 把 `~/Videos/口播.mp4` 和 `~/Videos/DJI.WAV` 对齐粗剪干净，再交给 `wishcut-talking-head` 按 `wishcut-amber` 主题加上开场发丝遮挡贴脸字和液态玻璃录屏卡片，先出静帧给我看。」
- **精准局部修改（零整片重渲）**：
  > 「第 0:18 的录屏卡片字有点小，帮我把 crop 放大一点，先重出这一帧静帧给我确认。」

---

## 开源致谢与协议

- **代码与 Skill 文档**：[MIT License](LICENSE)，个人自用、商业交付与二次开发均可自由使用。
- **特别致谢**：光学液态玻璃 SDF 折射思路、四版式节奏编排与防返工体检规范深受 MIT 开源项目 [`Hchen1218/alexcut`](https://github.com/Hchen1218/alexcut) 与 Apple WWDC25 *Meet Liquid Glass* 启发；`wishcut` 在此基础上补齐了全离线口播粗剪、单/双轨音频自动路由、剪映 `.fcpxml` 逃生舱、跨平台硬件适配、发丝遮罩切镜防残影与流式多核并行加速。
- **内置字体**：`ChillDuanSans_CondensedBold.otf`（寒蝉端黑体 · 窄黑）与 `Anton-Regular.ttf` 均采用 **SIL OFL 1.1** 开源协议，详见 [ASSET-NOTICE.md](ASSET-NOTICE.md)。
