---
name: wishcut-roughcut
description: >-
  本地离线口播粗剪 Skill：按素材自动分流单轨直录或双轨外录对齐、跨平台离线转写词级时间戳、
  剔除口误与气口、抽帧拼图挑眼神，输出剪映/FCP/达芬奇通用 FCPXML 1.9、SRT 字幕与预览 MP4。
  当用户需要粗剪口播、删气口和重说、对齐外录麦或导出剪映工程时使用。
---

# wishcut-roughcut

将原始口播在本地离线粗剪为干净底片，输出 `.fcpxml`（1.9）、`.srt`、`words.json` 及可选预览 MP4。后续需要液态玻璃与贴脸包装时，直接衔接 `wishcut-talking-head`。

> 脚本位于 `<WISHCUT>/core/`（本文件上两级目录）。所有用户素材与产出写在用户自己的项目目录，不写入本仓库。

## 1. 环境检查与素材分流

先运行 `python3 <WISHCUT>/core/env.py`，再根据用户提供的素材选择入口：

- **单轨直录**（1 个带音轨视频，如 Pocket 3 / 手机直录）：跳过对齐，按需做响度统一（`-17 LUFS`）或直接进入第 2 步。
- **双轨外录**（视频 + 独立外录音频）：运行 `audio.py prepare --video ... --audio ...` 做毫秒级对齐与合轨。
- **已粗剪成片**：直接移交 `wishcut-talking-head`。

```bash
# 单轨直录（可选标准化响度）
python3 <WISHCUT>/core/audio.py prepare \
  --video "<原片.mp4>" --out-video "<work>/01_prepared.mp4"

# 双轨外录（自动互相关对齐 + 无损合轨）
python3 <WISHCUT>/core/audio.py prepare \
  --video "<手机原片.mp4>" --audio "<外录麦.wav>" \
  --out-video "<work>/01_synced.mp4" --out-wav "<work>/01_synced.wav"
```

## 2. 离线词级转写

```bash
python3 <WISHCUT>/core/transcribe.py \
  --input "<work>/01_prepared.mp4" \
  --out-dir "<work>/asr" \
  --engine auto \
  --terms "专有名词,英文缩写"
```

产出 `words.json`、`transcript.txt`、`transcript.srt`。

## 3. 语义挑段与候选核对

1. 阅读 `transcript.txt`（对照文稿如有），重说多遍的句子保留流畅版，剔除口误与 `>0.35s` 空白停顿。
2. 仅对存在多遍候选的区间抽帧拼图，核对眼神与口型闭合：

```bash
python3 <WISHCUT>/core/roughcut.py sheet \
  --video "<work>/01_prepared.mp4" \
  --spans "12.4-18.8,45.2-52.0" \
  --out "<work>/candidates.jpg"
```

3. 请用户确认删减方案后生成 `<work>/cuts.json`：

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

## 4. 导出工程与预览

```bash
# 导出 FCPXML 1.9 + SRT + 预览 MP4
python3 <WISHCUT>/core/roughcut.py build \
  --plan "<work>/cuts.json" --out-dir "<project>/01_roughcut"

# 仅导出工程与字幕（进剪映精修）
python3 <WISHCUT>/core/roughcut.py build \
  --plan "<work>/cuts.json" --out-dir "<project>/01_roughcut" --no-render
```

交付时提示用户：剪映专业版首页点 `...` → `导入 PR 或 FCP 工程` 选择 `.fcpxml`，再导入 `.srt`；如需自动视觉包装，直接把预览 MP4 和 `words.json` 交给 `wishcut-talking-head`。
