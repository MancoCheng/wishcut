---
name: wishcut-roughcut
description: >-
  全离线口播自动粗剪 Skill：自动识别单轨直录或双轨外录（如手机+大疆麦独立音频）并毫秒级对齐、
  跨平台离线语音转写提取词级时间戳、删气口与重复口误、抽帧拼图挑眼神，最终导出剪映/FCP/达芬奇通用的
  分段 FCPXML 1.9 + SRT 字幕 + 恒定帧率预览 MP4。
  当用户说「AI 剪口播」「帮我粗剪口播」「删气口和口误」「对齐外录麦克风」「导剪映工程」时触发。
---

# wishcut-roughcut｜全离线口播粗剪 Skill

把一段杂乱、磕巴、反复重说的原始口播素材，**100% 本地离线**粗剪成干净底片，并默认交付「剪映 / Final Cut Pro / 达芬奇可导入分段工程 `.fcpxml` + 严格对齐 `.srt` + 词级 `words.json`」，随时留有人工微调逃生舱；若用户还要加液态玻璃和贴脸运镜，可直接把产出交接给 `wishcut-talking-head`。

> 所有脚本位于本仓库根目录 `<WISHCUT>/core/`（`<WISHCUT>` 为本文件往上两级目录）。**严禁把用户素材或产出写进仓库目录**，请全部落在用户的项目工作目录。

---

## 核心原则：按素材形态自动路由，绝不写死流程

启动前先检查环境：`python3 <WISHCUT>/core/env.py`

收到用户素材后，**先看目录里有什么文件，再决定走哪条路径**：

| 用户输入形态 | 自动路由动作 |
| :--- | :--- |
| **单轨直录**（仅 1 个带音轨视频，如 Pocket 3 / 手机直录） | **跳过双轨对齐**；按需跑 `audio.py prepare` 统一响度到 `-17 LUFS`（或 `--no-normalize` 直接进第 2 步） |
| **双轨外录**（1 个视频 + 1 个独立外录 `.wav/.m4a`） | 跑 `audio.py prepare --video ... --audio ...` 做宽范围（±120s）互相关毫秒级对齐 + 无损视频直拷合轨 |
| **已粗剪完的干净口播** | 本 Skill 无需运行，直接移交 `wishcut-talking-head` |

---

## 标准 4 步工作流（每一步均可停下确认）

### 第 1 步：音画准备（按单/双轨自动分支）

```bash
# 情况 A：单轨直录（跳过对齐，仅标准化人声响度）
python3 <WISHCUT>/core/audio.py prepare \
  --video "<原片.mp4>" \
  --out-video "<work>/01_prepared.mp4"

# 情况 B：双轨外录（自动毫秒级音画同步 + 无损直拷合轨）
python3 <WISHCUT>/core/audio.py prepare \
  --video "<手机原片.mp4>" \
  --audio "<外录麦.wav>" \
  --out-video "<work>/01_synced.mp4" \
  --out-wav "<work>/01_synced.wav"
```

### 第 2 步：跨平台全离线转写（词级时间戳）

自动按本机硬件选最快离线后端（Apple Silicon 优先 `mlx-whisper`，Windows/Linux/Intel Mac 自动切 `faster-whisper` 或 `sensevoice` / `whisper-cpp`）：

```bash
python3 <WISHCUT>/core/transcribe.py \
  --input "<work>/01_prepared.mp4" \
  --out-dir "<work>/asr" \
  --engine auto \
  --terms "片子里的专有名词,英文缩写"
```

产出：`<work>/asr/words.json`（词级与句级时间戳）、`transcript.txt`、`transcript.srt`。

### 第 3 步：语义挑段 + 候选眼神核对（省 Token、防删错句）

1. 读取 `transcript.txt`（及用户原稿如有），按“同一句重录多遍时优先保留最后一遍流畅版、剔除明显口误与 `>0.35s` 空白气口”的原则拟定初选时间段；
2. **仅对存在多遍候选的段落**调用抽帧拼图，快速核对眼神、口型闭合与表情：

```bash
python3 <WISHCUT>/core/roughcut.py sheet \
  --video "<work>/01_prepared.mp4" \
  --spans "12.4-18.8,45.2-52.0" \
  --out "<work>/candidates.jpg"
```

3. 把拟定的删减方案与候选说明发给用户确认，再落盘为 `<work>/cuts.json`：

```json
{
  "project_name": "roughcut_v1",
  "event_name": "口播粗剪",
  "source_video": "/abs/path/to/01_prepared.mp4",
  "fps": 30,
  "cuts": [
    {
      "title": "01 开场",
      "start": 12.40,
      "end": 18.80,
      "captions": [[12.50, "第一句字幕"], [15.10, "第二句字幕"]]
    }
  ]
}
```

### 第 4 步：一键交付（剪映工程逃生舱 + 预览成片）

```bash
# 默认：导出分段 FCPXML 1.9 + SRT + 恒定帧率预览 MP4
python3 <WISHCUT>/core/roughcut.py build \
  --plan "<work>/cuts.json" \
  --out-dir "<project>/01_roughcut"

# 纯剪映用户极速模式：只吐 .fcpxml + .srt，几秒交付不渲染 MP4
python3 <WISHCUT>/core/roughcut.py build \
  --plan "<work>/cuts.json" \
  --out-dir "<project>/01_roughcut" \
  --no-render
```

**交付给用户时顺带告知：**
- 想直接进剪映微调：剪映专业版首页点 `...` → `导入 PR 或 FCP 工程` 选择 `.fcpxml`，再导入同目录 `.srt`；
- 想继续全自动加液态玻璃与贴脸运镜：直接带着刚产出的 `roughcut_v1.mp4` 和 `words.json` 进入 `wishcut-talking-head`。
