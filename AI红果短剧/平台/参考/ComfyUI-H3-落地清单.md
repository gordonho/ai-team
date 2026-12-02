# ComfyUI H3 落地清单（**不下权重版**）

> ## ⚠️ 最终分工（2026-12-02 定案，覆盖本文其余章节的叙述）
>
> **H3 视频与音频全部由本机 Phosphene 生成，ComfyUI 不参与 H3 推理、不下载任何 H3 权重。**
>
> | 职责 | 承担者 | 说明 |
> |---|---|---|
> | H3 音视频生成（t2v / a2v） | **Phosphene**（本机，MLX） | 权重已就位（56GB），实测 t2v 出片 720×1280 / 3.04s / 照片级画质 |
> | TTS 出词 | **Phosphene** | `/speech/voices` + `/speech/generate` |
> | 工作流编排、节点图、非 H3 素材 | **ComfyUI**（本机 8188 / 容器 8189） | 0.47.0 + MPS 可用，作为编排层与扩展生成通道 |
> | 云端 H3（Partner Node） | ComfyUI，**备用** | 仅当本机产能不足时启用，需 Comfy 账户 credits |
>
> 下面是 2026-12-01 的调研原文（当时设想"云端 H3 为主"），保留作为
> **云端备份路线**的技术储备；**当前实现不以它为主线**。
> 文中"ComfyUI 跑 H3"的表述均指云端 Partner Node 路线，不是当前本地路径。

---

**状态**：调研完成。**不下 H3 权重、不装本地模型**（Owner 2026-12-01 决定）。

**Owner 决定的原因**：本机 M4 / 32GB 统一内存 / **磁盘仅剩 20GB**，
而 Comfy-Org/MiniMax-H3 权重仓库总量 **535 GB**，R2V 子集也要 ~41GB。
本机装不下，也没必要装——**ComfyUI 的 Partner Node（API 模式）根本不需要权重**。

---

## 1. 结论：ComfyUI 用 API 节点，零下载

| | 本地权重路线 | ★ API 节点路线（采用） |
|---|---|---|
| 磁盘 | 41–535 GB | **0** |
| 显存 | 32GB 跑不动 | **不需要 GPU** |
| 速度 | 480p/5s 要 8 分钟 | 快（MiniMax 服务器） |
| 成本 | 电费 | **按秒计费，credits** |
| 授权 | 需自购 MiniMax 商用许可 | Comfy 账户余额，**产出已含商用权** |

Partner Node 的定义（官方原文）：
> "The API workflows run generation on MiniMax's servers, so **no model downloads
> or local GPU is required**, and each second of generated video is billed to your
> Comfy API account."

要求：Comfy 账户已登录 + **账户 credits 余额 > 0**（Partner Node 不支持免费使用）。

---

## 2. 两条 API 工作流线

### 线 A：`MiniMax H3 Reference to Video`（R2V，参考音频驱动）

**这是我们主线对应的**——参考图（角色定妆照）+ 参考音频（TTS）→ 对口型片段。

模板：`api_minimax_h3_r2v.json`（模板库搜 "MiniMax H3 R2V"）

**R2V API 硬约束（官方原文）**：
1. 引用按**顺序**在 prompt 里标：`Image 1` / `Video 1` / `Audio 1`
2. 上限 9 图 / 3 视频 / 3 音频；**每段视频或音频必须 2–15 秒**；
   引用视频与音频**各自总量上限 15 秒**
3. **音频必须有视觉锚**——没有至少一张参考图或一段参考视频，音频用不了
4. 参考视频必须是 23.976–60 FPS
5. prompt 里**给每个引用分配角色**（身份/风格/动作/声音）效果明显更好

> **【实测约束】只对 R2V 成立，不影响我们现有交付路径。**
> 我们的 15 条台词段里**有 9 条短于 2 秒**（s06 1.83、s10 1.88、s16 1.38、s18 1.50、
> s20 0.62、s25 1.42、s27 1.50、s29 1.50、s31 0.96），占 60%。逐句 WAV 不能直接喂给 R2V。
>
> **但这不是我们方案有问题**：2 秒下限属于「音频当参考输入」的 R2V 模式；
> 我们现有的 13 条对话走的是 **a2v**（给一张图加一段音频让它对口型），不是 R2V，
> 而且 13 条已跑通、20 段资产齐全。这条限制只影响「要不要换成 ComfyUI 云 API」。
>
> 真要走 R2V 时的绕法（现在不需要做）：把连续短句**合并成 ≥2s 的参考音频**
> （音轨本来就要先拼成完整一条），再用提示词指定哪句在哪段说；或者走线 B。

### 线 B：`MiniMax H3 Max Lip Sync`（★ 短台词首选）

**ComfyUI 0.44.0+ 的新节点**，专门做「让静图跟着音频动嘴」。

| 项 | 值 |
|---|---|
| 输入 | 单张图（≥256×256，宽高比 0.4–2.5）+ 音频（**5–899 秒**） |
| 输出 | **长度 = 音频长度**（不是固定窗口） |
| 档位 | 480P / 768P / 1080P / 2K |
| 可选 | `transcription` 开关——先转写音频再对嘴 |

**定价（credits/秒）**

| 480P | 768P | 1080P | 2K |
|---|---|---|---|
| 15.09 | 24.14 | 48.28 | 96.55 |

超过 15 秒后乘 1.2 倍系数。

> **这条完全匹配我们的场景**：我们的完整音轨是 **59.875 秒**，
> 音频 5–899 秒的限制绰绰有余；输出长度=音频长度，**不需要凑 5 秒窗口**。
> 逐句短台词不再是问题。

### 其他相关节点

| 节点 | 用途 | 768P credits/s |
|---|---|---|
| H3 Max Lip Sync | 静图对口型 | 24.14 |
| H3 Max Extend Video | 续接视频（1.625–60s） | 24.14 |
| H3 Max Reframe Video | 改画幅 | 24.14 |
| H3 Max Camera Control | 运镜控制 | 24.14 |
| H3 Max Recast | 换脸（1–4 张参考照） | 90.52（最贵） |
| H3 R2V | 参考图+视频+音频 | 27.16 + 超 5 张图每张 12.07 |

H3 Max 更快更便宜：**480P 15.09 / 768P 24.14 credits/秒**，比基础 H3（768P 27.16）低。
需要 ComfyUI **≥ 0.34.3**（R2V for Max）、**≥ 0.34.4**（Max Turbo）。

---

## 3. 成本估算（EP01 一集）

| 方案 | 计费时长 | credits | 备注 |
|---|---|---|---|
| **B. Lip Sync 480P** | 59.875s | **903** | 输出=音频长度，最省 |
| B. Lip Sync 768P | 59.875s | 1,446 | 正式出片建议 |
| A. R2V 768P | 13 条 × 5s 最小窗口 = 65s | 1,766 + 参考图 | 短句要合并 |
| 本机 Phosphene | 26.02s 台词 | **0**（电费） | 已跑通 13/13 |

credits 换算：官方基准 **4399 CNY = 500000 credits** → 1 credit ≈ 0.0088 CNY
- Lip Sync 480P 一集 ≈ 903 credits ≈ **7.9 CNY**
- Lip Sync 768P 一集 ≈ 1446 credits ≈ **12.7 CNY**

> 第三方 API（metaso.cn）报 768P **0.09 CNY/s**、2K 0.15 CNY/s，比官方低 80%，
> 但那是第三方，不走 Comfy，工作流要另写。**先用官方 Partner Node 验证，划算再议。**

---

## 4. 官方 Prompt 指南（免费，必读）

| 指南 | 链接 |
|---|---|
| 基础模式（T2VA / I2VA / FL2VA / L2VA） | `huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/docs/VIDEO_PROMPT_WRITING_GUIDE_base_en.md` |
| **全参考模式（R2V）** | `huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/docs/VIDEO_PROMPT_WRITING_GUIDE_ref_en.md` |

R2V 指南覆盖：改写输出结构、主体定义、引用标签、**保留度分析**、给每个引用分配角色。

---

## 5. 落地步骤

```bash
# 1) 装 ComfyUI（不需要 GPU，不需要 H3 权重）
git clone https://github.com/comfyanonymous/ComfyUI
cd ComfyUI && pip install -r requirements.txt
python main.py          # 浏览器打开后登录 Comfy 账户，确保 credits > 0

# 2) 取工作流 JSON 入库（不下载模型）
git clone --depth 1 https://github.com/Comfy-Org/workflow_templates
#   templates/api_minimax_h3_r2v.json
#   templates/api_minimax_h3_max_lipsync*.json（名字以实际为准）

# 3) 导入模板库 → Video → MiniMax H3

# 4) 先用一条测：key 1（2.96s，定妆照 STILL-01_v1 + WAV）
#    → 与 Phosphene 的 H3 成品对照，看口型和画面哪个好

# 5) 平台接 ComfyUI：写 平台/引擎/引擎-ComfyUI.py（调 Comfy API 推任务）
```

**ComfyUI API 调用**：ComfyUI 本身有 `/prompt` HTTP 接口，可以从我们的平台脚本直接推任务，
不需要人工点界面——这是平台化的关键。

---

## 6. 与本机 Phosphene 的分工（不变）

| | ComfyUI API | Phosphene 本机 |
|---|---|---|
| 跑什么 | 正式出片、口型定稿 | 快速试稿、口型验证、批量 draft |
| 成本 | credits | 电费 |
| 优势 | 快、有 Lip Sync/Extend/Recast 等专业节点、2K | 免费、已跑通、可断点续跑 |
| 限制 | 按秒计费；R2V 有 2s 下限（9 条短台词受影响，R2V 专用，不影响 a2v） | 慢、只有 a2v/T2V、640×384 draft |

---

## 7. 待办

- [ ] WorkBuddy 拍板 credits 预算（一集 8–13 CNY，30 集约 240–390 CNY）
- [ ] 装 ComfyUI + 登录账户 + 充值 credits
- [ ] 取 `api_minimax_h3_r2v.json` 与 Lip Sync 模板入库
- [ ] 用 EP01 key 1 跑通第一条，与 Phosphene 对照
- [ ] 写 `平台/引擎/引擎-ComfyUI.py`（走 `/prompt` HTTP 接口）
- [ ] 商用授权确认（API 产出已含商用权；仍需在红果侧做权属备案）
- [ ] 官方 R2V prompt 指南通读，改写我们的 prompt 模板
