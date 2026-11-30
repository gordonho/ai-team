# EP01 a2v 出片台账

镜 1–3 共 14 条 a2v 逐条登记。产物路径一律写 **SSD 真实路径**（`/Volumes/SSD-HFS/Phosphene Models/`），不写 `outputs/` 软链。
每出一条补一行，提交一件事记一笔。r/lag/嘴动比由 `~/.hermes/cache/scratch/a2v_lipsync.py` 实测填；嘴动比＝有声帧/无声帧平均张嘴比。

- 提交口径（Owner 21:08 固定）：`mode=a2v engine=ltx width=576 height=1024 seed=1742511426 quality=standard enhance=false upscale=fit_720p a2v_scene_sound=off`，**不带 frames**，引擎按 H3 档 5 秒窗口。Compact 底模会把 576×1024 钳到 448×768 再 upscale，属正常。
- 首帧统一 `STILL-01_v1.png`（镜 1）。
- 门槛：r ≥ 0.25 过；r < 0.20 重拍。Owner 21:11 起改「边跑边验」——不再逐条卡验收，出问题事后叫停重跑。

## 镜 1

| 条号 | 镜/句 | 台词 | WAV 真实路径 | 时长 | 首帧 | 任务号 | 产物真实路径 | elapsed | r / lag / 嘴动比 |
|---|---|---|---|---|---|---|---|---|---|
| R2 | 镜1句1 | 我丈夫死了四天，警察说是意外。 | `04-音频/EP01/校准-我丈夫死了四天-13字.wav` | 2.960s | STILL-01_v1.png | `j-1a22c8572e4-027` | `/Volumes/SSD-HFS/Phosphene Models/Live_action_vertical_9_16_a_2.mp4` | 520.89s | +0.853 / +5 / 1.03（音轨 r=+0.998） |
| R3 | 镜1句2 | 可我去公司问一句都不行。 | `04-音频/EP01/试音-林晚-serena-定制指令-12字.wav` | 2.000s | STILL-01_v1.png | `j-1a22c917bc6-028` | 待跑完填 | 待填 | 待填 |

## 待补（镜 1 余下）

| 条号 | 镜/句 | 台词 | WAV 真实路径 | 时长 | 首帧 |
|---|---|---|---|---|---|
| R4 | 镜1句3 | 所以，你来。 | `04-音频/EP01/校准-所以你来-4字.wav`（文件名写 4 字，实为 5 字） | 1.840s | STILL-01_v1.png |
| R5 | 镜1句4a | 从今天起，你替我去上班。 | `04-音频/EP01/speech_20261130_171335_实测-镜1句4a.wav` | 2.880s | STILL-01_v1.png |
| R6 | 镜1句4b | 我去查他是怎么死的。 | `04-音频/EP01/speech_20261130_171343_实测-镜1句4b.wav` | 1.860s | STILL-01_v1.png |
