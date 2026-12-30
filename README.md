# wishcut · 许愿剪

> 江慢成（Manco）开源的 AI 视频剪辑 Skill 套件：口播粗剪、口播液态玻璃动效与旅行四角抠像定格卡点。

兼容支持 Agent Skills 的本地 AI 工具（**Antigravity / Codex / Claude Code / Cursor / 豆包工作 / WorkBuddy / DeepSeek Harness** 等），支持 macOS / Windows / Linux。

## 包含的 Skill

| Skill | 定位 | 核心能力 |
| :--- | :--- | :--- |
| **`wishcut-roughcut`** | 口播离线粗剪 | 单/双轨音画对齐、离线语音转写、删口误与停顿、导出剪映/FCP/达芬奇工程与字幕 |
| **`wishcut-motion-liquid-glass`** | 口播液态玻璃动效 | 光学折射液态玻璃、悬浮信息卡、发丝遮挡贴脸字、静帧预览与分段重渲 |
| **`wishcut-beat-4corner`** | 旅行四角抠像定格卡点 | 主镜头推镜定格 3D 抠像 + 四角 4/8/16 拍循环定格、9:16/16:9/3:4、光流变速、HDR 还原与单镜头校色 |

## 快速开始

### 1. 自动安装（推荐）

发给你的本地 AI 工具即可：

> 帮我安装 GitHub 上 `https://github.com/MancoCheng/wishcut` 里的剪辑 Skill，并配好必需依赖。

也可按需只装单个 Skill（如只装 `wishcut-beat-4corner`）。

### 2. 常见场景指令示例

- **口播粗剪**：「把 `~/Videos/口播.mp4` 删掉口误、重说和停顿，同时产出可以导入剪映的工程。」
- **口播液态玻璃包装**：「把 `~/Videos/口播.mp4` 粗剪干净，再用液态玻璃风格包装出来，先出几张预览画面给我看。」
- **旅行四角抠像定格卡点**：「把 `~/Videos/旅行素材` 剪成 9:16 旅行四角抠像定格卡点，再顺手出一版 16:9 横屏，音乐用 `bgm.mp3`。」
- **局部微调**：「第 0:18 的录屏卡片放大一点，只重渲这一段」或「把右上角第 2 格换成雪山那段，左下角去一下隔窗雾感」。

<details>
<summary>手动安装与按需依赖（macOS / Windows / Linux）</summary>

#### 1. 克隆并安装基础依赖

```bash
git clone https://github.com/MancoCheng/wishcut.git
cd wishcut

# FFmpeg：macOS `brew install ffmpeg` / Windows `winget install Gyan.FFmpeg` / Linux `sudo apt install ffmpeg`
pip install -r requirements.txt
```

#### 2. 环境自检

```bash
# Windows 用 python
python3 core/env.py
python3 core/demo.py --out ./tmp/wishcut-demo
```

#### 3. 挂载到 AI 工具

```bash
# macOS / Linux
mkdir -p ~/.agents/skills
ln -s "$(pwd)/skills/wishcut-roughcut" ~/.agents/skills/wishcut-roughcut
ln -s "$(pwd)/skills/wishcut-motion-liquid-glass" ~/.agents/skills/wishcut-motion-liquid-glass
ln -s "$(pwd)/skills/wishcut-beat-4corner" ~/.agents/skills/wishcut-beat-4corner
```

```powershell
# Windows PowerShell
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
Copy-Item -Recurse -Force ".\skills\wishcut-*" "$HOME\.agents\skills\"
```

#### 4. 按需依赖

- **离线语音转写（`wishcut-roughcut`）**（国内慢可加 `HF_ENDPOINT=https://hf-mirror.com`）：
  - Apple Silicon Mac：`pip install mlx-whisper opencc-python-reimplemented`
  - Windows / Linux / Intel Mac：`pip install faster-whisper opencc-python-reimplemented`
- **发丝遮挡（`wishcut-motion-liquid-glass`）**：
  ```bash
  pip install mediapipe
  mkdir -p models
  curl -L -o models/selfie_multiclass_256x256.tflite \
    https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_multiclass_256x256/float32/latest/selfie_multiclass_256x256.tflite
  ```
- **前景抠像（`wishcut-beat-4corner`）**：
  - macOS 14+：原生 Apple Vision，免装（需 Xcode 命令行工具）。
  - Windows / Linux：`pip install "rembg[cpu]"`（首次拉取 `u2net.onnx` 至 `~/.u2net/`，可用 `U2NET_HOME` 指定目录）。

</details>

## 仓库结构

```text
wishcut/
├── core/                            # 跨平台渲染与分析引擎（含 macOS 原生 swift/ 加速）
├── presets/                         # 主题预设（wishcut-amber / wishcut-cobalt）
├── assets/fonts/                    # SIL OFL 1.1 开源字体（得意黑、寒蝉端黑体、Anton）
├── examples/                        # 时间轴与卡点 JSON 示例
└── skills/
    ├── wishcut-roughcut/            # 口播离线粗剪
    ├── wishcut-motion-liquid-glass/ # 口播液态玻璃动效
    ├── wishcut-beat-4corner/        # 旅行四角抠像定格卡点
    └── (planned) wishcut-motion-* / wishcut-beat-*
```

## 协议与致谢

- 代码与文档采用 [MIT License](LICENSE)；内置字体遵循 **SIL OFL 1.1**，不内置第三方版权音频与音效（见 [ASSET-NOTICE.md](ASSET-NOTICE.md)）。
- 光学液态玻璃折射思路与分镜体检方法致谢 MIT 开源项目 [`Hchen1218/alexcut`](https://github.com/Hchen1218/alexcut) 与 Apple WWDC25 *Meet Liquid Glass*。
