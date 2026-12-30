# `project.json` 字段速查

路径支持绝对路径或相对 `project.json` 的路径。

| 字段 | 说明 |
| :--- | :--- |
| `aspect` | `"9:16"`（`1080×1920`）/ `"16:9"`（`1920×1080`）/ `"3:4"`（`1080×1440`） |
| `fps` | 输出帧率，默认 `60` |
| `output` / `work_dir` | 成片路径 / 缓存与质检目录 |
| `color_grade` | `"ccd_film"` / `"clean"` / `"warm_sunset"` / `"none"` |

## `timing`
- `freeze_time`：主镜头定格并切入第 1 拍的秒数
- `bpm`：曲速（或用 `slots` 传入 4/8/16 个秒数覆盖）
- `total_duration`：总时长（秒）

## `hero`
- `path` / `src_start` / `src_end`：主镜头路径与起止秒数
- `zoom_start` / `zoom_end`：推镜倍率（`1.0` 为满画幅）
- `center_start` / `center_end`：归一化焦点 `[cx, cy]`（`0..1`，左上原点）
- `optical_flow`：是否光流补帧（`--fast` 跳过）
- `speed_ramp`：`{"enabled": true, "boost": 0.62, "peak_pos": 0.72, "width": 0.27}`
- `cutout`：`{"erode": 0.9, "body_shadow": 0.36, "foot_shadow": 0.48}`

## `corners`（`TL` / `TR` / `BL` / `BR`）
每角数量一致（各 `1` / `2` / `4` 条），末条自动定格至片尾；视频与图片通用：
- `path`：视频或图片路径（自动处理 10-bit HLG/PQ HDR 与 HEIC）
- `ss`：视频截取起点（秒，图片忽略）
- `crop`：`"auto"`（竖拍进横屏自动 `upper_mid`）/ `"center"` / `"top"` / `"upper_mid"` / `"bottom"` / `"left"` / `"right"` / `"zoom108"` / `"trim_bottom"` / `"lift_face"`
- `crop_x` / `crop_y` / `zoom`（可选）：`0..1` 锚点与缩放倍率，覆盖 `crop`
- `grade`（可选）：`dehaze_mist` / `clean_coastal` / `dehaze_glass` / `crisp_snow` / `bright_clouds` 或自定义 FFmpeg 滤镜串

## `audio` & `effects`
- `audio`：`path`（留空自动静音）、`start`、`fade_out`（默认 `0.25`s）、`master_eq`、`mute`
- `effects`：`beat_pop`、`beat_pop_scale`、`beat_pop_frames`、`finale_zoom`、`finale_zoom_start`、`freeze_last_slot`（默认 `true`，片尾留白 > 1.35 拍时第 4 角同步定格）
