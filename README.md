# wishcut · 许愿剪

> 江慢成（Manco）开源的 AI 视频剪辑 Skill 套件：本地离线口播粗剪、剪映工程导出、口播液态玻璃动效包装与流式多核渲染。

兼容支持 Agent Skills 的本地 AI 工具（**Antigravity / Codex / Claude Code / Cursor / 豆包工作 / WorkBuddy / DeepSeek Harness** 等），支持 macOS / Windows / Linux。

## 快速开始

### 一句话让 AI 自动安装（推荐）

打开你正在用的本地 AI 工具，直接把下面这句话发给它即可：

> 帮我安装 GitHub 上 `https://github.com/MancoCheng/wishcut` 里的两个剪辑 Skill（`wishcut-roughcut` 和 `wishcut-motion-liquid-glass`），检查本机环境并配好必需依赖；如果国内下载离线语音模型较慢，请使用 `hf-mirror` 镜像。

装好后，把你的口播原片放进文件夹，像聊天一样对 AI 许愿即可：

- **只做粗剪（可导进剪映精修）**：「用 `wishcut-roughcut` 把 `~/Videos/口播.mp4` 删掉口误、重说和停顿，导出剪映工程 `.fcpxml` 和 `.srt`。」
- **粗剪 + 液态玻璃动效一条龙**：「用 `wishcut-roughcut` 和 `wishcut-motion-liquid-glass`，把 `~/Videos/口播.mp4` 粗剪干净，再按液态玻璃风格包装出来，先出静帧给我看。」
- **局部微调**：「第 0:18 的录屏卡片放大一点，先重出静帧确认，再只重渲这一段。」

<details>
<summary>手动命令行安装与可选模块说明（供开发者参考，AI 自动安装时也会读取这里的精确步骤）</summary>

#### 1. 克隆仓库并安装基础依赖

```bash
git clone https://github.com/MancoCheng/wishcut.git
cd wishcut

# 安装 FFmpeg（macOS: brew install ffmpeg / Windows: winget install Gyan.FFmpeg / Linux: sudo apt install ffmpeg）
pip3 install -r requirements.txt
```

#### 2. 环境检查与无素材自检

```bash
python3 core/env.py
python3 core/demo.py --out ./tmp/wishcut-demo
```

打开 `./tmp/wishcut-demo/demo_sheet.jpg` 确认液态玻璃卡片、双水滴与玻璃大字正常渲染即可。

#### 3. 挂载到 AI 工具

将 `skills/` 下的子 Skill 链接或复制到所用工具的 skills 目录，例如：

```bash
mkdir -p ~/.agents/skills
ln -s "$(pwd)/skills/wishcut-roughcut" ~/.agents/skills/wishcut-roughcut
ln -s "$(pwd)/skills/wishcut-motion-liquid-glass" ~/.agents/skills/wishcut-motion-liquid-glass
```

#### 4. 可选模块（按需安装）

- **发丝遮挡（贴脸字藏在头发后）**：
  ```bash
  pip3 install mediapipe
  mkdir -p models
  curl -L -o models/selfie_multiclass_256x256.tflite \
    https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_multiclass_256x256/float32/latest/selfie_multiclass_256x256.tflite
  ```
- **离线语音转写**（国内网络首次下载模型建议加 `HF_ENDPOINT=https://hf-mirror.com`）：
  - Apple Silicon Mac：`pip3 install mlx-whisper opencc-python-reimplemented`
  - Windows / Linux / Intel Mac：`pip3 install faster-whisper opencc-python-reimplemented`（8GB 轻薄本可选 `--model small` 或搭配 SenseVoice INT8）

</details>

## 仓库结构

```text
wishcut/
├── core/                            # 跨平台共享引擎（音频、离线转写、液态玻璃、发丝遮罩、多核合成）
├── presets/                         # 主题预设（默认 wishcut-amber 琥珀金，附 wishcut-cobalt 科技蓝）
├── assets/fonts/                    # 内置 SIL OFL 1.1 可商用开源字体（寒蝉端黑体·窄黑 & Anton）
├── examples/                        # 时间轴 JSON 示例
└── skills/
    ├── wishcut-roughcut/            # 口播离线粗剪 + FCPXML 1.9（剪映/FCP/达芬奇）
    ├── wishcut-motion-liquid-glass/ # 口播液态玻璃动效 + 发丝遮挡贴脸字 + 甩镜包装
    └── (planned) wishcut-motion-* / wishcut-beat-*  # 后续按动效/卡点类型独立扩展
```

## 核心能力

- **单/双轨自动识别**：单轨直录（如 Pocket 3、手机直收）直接进转写；双轨外录（视频 + 独立外录音频）自动做宽范围互相关毫秒级对齐并合轨。
- **本地离线转写与静音切分**：按本机环境自动选择离线引擎（Apple Silicon 用 `mlx-whisper`，Windows / Linux / Intel Mac 用 `faster-whisper` / `SenseVoice` / `whisper.cpp`），首次下载一次模型（约 230 MB – 1.5 GB）后永久本地离线复用，普通 8GB 轻薄本也可运行。
- **剪映工程导出**：`wishcut-roughcut` 直接输出分段 `.fcpxml`（1.9）+ `.srt`，支持 `--no-render` 快速导入剪映专业版、Final Cut Pro 或达芬奇继续精修。
- **光学液态玻璃与发丝遮挡**：`wishcut-motion-liquid-glass` 提供 SDF 边缘折射、亮度自适应字色、双水滴融合与玻璃大字；MediaPipe 人像遮罩按帧差自动检测切镜，平滑发丝边缘。
- **流式多核与分段重渲**：按本机 CPU 和内存自动分配并发数，分块流式渲染后无损拼接；先验安全区与静帧总览，再按 `--range` 局部重渲改动段。

## 协议与致谢

- 代码与文档采用 [MIT License](LICENSE)；内置字体遵循 **SIL OFL 1.1**（见 [ASSET-NOTICE.md](ASSET-NOTICE.md)）。
- 光学液态玻璃折射思路与分镜体检方法致谢 MIT 开源项目 [`Hchen1218/alexcut`](https://github.com/Hchen1218/alexcut) 与 Apple WWDC25 *Meet Liquid Glass*。
