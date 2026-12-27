# Asset & License Notice

本仓库严格区分代码授权、开源字体授权与用户自备素材边界：

## 1. 代码与 Skill 文档
- 仓库内所有 Python 代码、预设配置与 `SKILL.md` 均采用 **MIT License**（见 `LICENSE`）。
- 光学液态玻璃折射思路与分镜体检规范致谢 MIT 开源项目 [`Hchen1218/alexcut`](https://github.com/Hchen1218/alexcut)。

## 2. 内置免费可商用开源字体（`assets/fonts/`）
均遵循 **SIL Open Font License 1.1**（见 `assets/fonts/OFL.txt`），个人、商业视频与二次开源均可合法免费使用：
- **`ChillDuanSans_CondensedBold.otf`**（寒蝉端黑体 · 窄黑）：作者 `Warren2060/ChillDuanSans`，基于思源黑体衍生，SIL OFL 1.1。
- **`Anton-Regular.ttf`**：Google Fonts，SIL OFL 1.1，用于英文重字冲击与编号徽标。

## 3. 仓库不包含（由用户自行准备并确认授权）
- **音效（SFX）与配乐（BGM）**：本仓库不附带任何音频文件。可使用 Freesound / Openverse 的 CC0 授权素材或已购商用曲库。
- **离线模型权重**：语音转写模型（MLX Whisper / SenseVoice ONNX / faster-whisper）与人像分割模型（MediaPipe `selfie_multiclass_256x256.tflite`）不打进 Git 仓库，按文档说明或脚本指引在本地按需下载。
