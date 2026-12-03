# 评级材料自动审核 · RatingDoc Audit

> 医院等级评审 / 电子病历评级 / 智慧服务分级申报前，把几百页 PDF 材料自动过一遍：
> 目录能不能跳、截图是不是完整屏、有没有测试账号、统计期够不够、条款缺了哪个、
> 每个项目有没有「在用」的佐证——**每条结论都带页码和原文摘录**，能直接改。

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab.svg)](https://www.python.org/)
[![Version](https://img.shields.io/badge/version-1.2.0-1a4f8a.svg)](CHANGELOG.md)

---

## 这是什么

一套**本地运行、不需要联网**的申报材料自查工具。给它医院的申报 PDF，它输出三样东西：

| 产物 | 内容 |
|---|---|
| **审核报告 HTML** | 评分与结论、问题清单（带证据截图与红框标注）、本级别要求对照表 |
| **整改清单 Excel** | 问题清单 + 要求清单 + 应用范围佐证 + 汇总，可直接分派给科室 |
| **原始 JSON** | 全部结论与证据坐标，便于接入自有流程 |

它解决的是「材料几百页，没人愿意逐页翻」的问题：把**能手判的规则**（格式、截图、编号、比例、缺项）交给程序，把**需要读懂语义的**（说明是否只复述界面、功能点是否真有证据）交给可选的大模型层，两者分开计分——**AI 只出提示，不参与评分**。

> ⚠️ 本项目是**自查工具**，不是官方评审系统，与任何评审机构无隶属关系。
> 所有结论仅供参考，最终以官方正式文本与现场评审为准。

---

## 支持的三套标准

| 标准 | 文号 / 版本 | 级别 | 覆盖对象 |
|---|---|---|---|
| 智慧医疗分级评价方法及标准 | 2025 版 | 0—8 级 | 医院整体智慧医疗应用水平 |
| 电子病历系统应用水平分级评价标准 | 试行（2018） | 0—8 级 | 电子病历各角色、各环节应用 |
| 医院智慧服务分级评估标准体系 | 国卫办医函〔2019〕236 号 | 1—5 级 | 面向患者的诊前/诊中/诊后智慧服务 |

三套标准的**项目体系、级别定义、评分口径完全不同**，不能混用：

- 2025 版与 2018 版按「项目 × 级别」逐条对照，级别之间彼此独立；
- 智慧服务（4S）是**累计口径**——申报 4 级，要同时满足 1—4 级**全部**功能点
  （4 级共 161 个功能点，本级新增 45 个），且有「基本项全部达标 + 选择项 ≥50% +
  总分不低于线」三道门槛。

因此规则是**按标准隔离**的：切到 4S 时，电子病历专属的检查项（分册结构、病案号配对、
参考范围一致性等）不会被执行，报告里会明确列出「本次未执行的检查项」，
避免把「没报问题」误读成「没问题」。

---

## 快速开始

```bash
git clone https://gitee.com/kuke2008/rating-doc-audit.git
cd rating-doc-audit

# 1) 安装依赖（跨平台，不含 OCR）
python -m pip install -r requirements.txt

# 2) 生成一份带典型缺陷的示例材料（虚构数据，可反复使用）
python samples/make_sample.py          # 电子病历 2018 版三册
python samples/make_sample_4s.py       # 智慧服务 4 级

# 3) 跑一次审核
python cli.py --files samples/示例_基本项.pdf samples/示例_选择项.pdf \
               samples/示例_数据质量.pdf \
               --standard 2018 --level 5 \
               --out 审核报告.html --xlsx 整改清单.xlsx --json result.json
```

命令行会打印评分与结论摘要，同时落盘 HTML / Excel / JSON。

### 本地 Web 界面

```bash
python app.py            # 默认 http://127.0.0.1:8765
```

浏览器里拖入 PDF、选标准与目标级别、点开始，结果直接在页面上看，也能下载报告和清单。

```bash
PORT=9000 HOST=0.0.0.0 python app.py     # 改端口 / 允许局域网访问
```

> 上传的材料保存在 `data/uploads/`、任务中间产物在 `data/jobs/`，
> 都已在 `.gitignore` 里排除。**审完请自行清理**，见下文「数据安全」。

### Docker

```bash
docker build -t ratingdoc-audit .
docker run -p 8765:8765 -v "$PWD/data:/app/data" ratingdoc-audit
```

Linux 镜像里没有 Windows 系统 OCR，截图页会退化为只用 PDF 文字层（报告会注明）。
要在 Linux 上读截图里的字，装 PaddleOCR 后端即可（见下）。

### 想读截图里的字（OCR）

评审材料大多是截图，PDF 里没有文字层。适配层会自动选后端，**两个后端任选其一**：

**Windows 10/11：系统自带 OCR**（零模型下载、全离线、最快）

```bash
pip install -r requirements-ocr-windows.txt
```

再到「设置 → 时间和语言 → 语言」安装中文语言包（含 OCR 组件）。

**Linux / macOS（或想在 Windows 上用同一套模型）：PaddleOCR**

```bash
pip install -r requirements-ocr-paddle.txt
```

完全离线部署时预置模型并指过去（否则首次识别会联网拉模型）：

```bash
export ZSAUDIT_OCR_BACKEND=paddle
export ZSAUDIT_PADDLE_MODEL_DIR=/opt/ppocr-models   # 其下有 det/ rec/ cls/
export PADDLE_PDX_CACHE_HOME=/opt/paddlex-cache      # 3.x 模型缓存
```

选择逻辑由 `ZSAUDIT_OCR_BACKEND` 控制：`auto`（默认，Win 先试系统 OCR）、
`windows`、`paddle`、`remote`、`mineru`、`none`（强制只读文字层，跑批最快）。
两个都不装也能跑，只是读不到截图内的文字，C 族（截图合规）与 AI 层的结论会变少。

**远程 PaddleOCR-VL（可选，第三后端）**：如果你的推理服务上已经有 `PaddleOCR-VL-0.9B`
（OpenAI 兼容接口，能直接吃 `image_url`），可以不用在本机装任何 OCR 依赖，把识别交给它。
页面「模型 / OCR 设置」里选「远程 PaddleOCR-VL」即可，也可以直接改 `rules/ocr.yaml`：

```yaml
backend: remote
remote:
  base_url: ""        # 留空则沿用 rules/ai.yaml
  api_key: ""         # 留空则沿用 rules/ai.yaml
  model: PaddleOCR-VL-0.9B
  timeout: 180
  max_side: 2200      # 送模型前压到长边 2200 内，太大既慢又容易退化重复
```

代价与边界（都是实测）：单张 1—20 秒（系统 OCR < 1 秒）；模型只回文字不给坐标，
证据框按行序在图上的纵向条带近似，`ink`（打码像素兜底）不计算；
部分截图会退化重复（输出几十个「| 性别 |」），已做折叠，但极端页仍可能只剩少量文字。

**远程 MinerU（可选，第四后端）**：如果院里已经有自建的 MinerU 文档解析服务
（`/v1/tasks` 异步任务 + `middle_json`），也能直接当 OCR 用——
它会给块级/表格级 bbox，表格能按行还原，证据框比 PaddleOCR-VL 准。
页面「模型 / OCR 设置」里选「远程 MinerU」，或改 `rules/ocr.yaml`：

```yaml
backend: mineru
mineru:
  base_url: "http://192.168.180.31:8000"   # 留空则看环境变量 ZSAUDIT_MINERU_URL
  tier: basic            # flash / basic / standard（见下）
  ocr_mode: ocr          # 截图页必须用 ocr，txt 只适合原生 PDF
  timeout: 180
  concurrency: 2         # 别超过服务端 max_concurrent_jobs
```

档位取舍（CPU 服务实测，同一张 1600×900 桌面截图）：

| 档位 | 单页耗时 | 文字完整度 | 表格 |
|---|---|---|---|
| `flash` | 2—6 秒 | 少（表格内容基本丢） | 不还原 |
| `basic` | 3—8 秒 | 较全，字段能成行 | 还原成 HTML，但合并单元格会串行 |
| `standard` | 40—100 秒（密集页 >240 秒超时） | 最全（`姓名:杨冬英` 能完整读出） | 按行还原，最准 |

默认 `basic`：够快、够用。要抠表格细节再临时换 `standard`（全册跑会非常慢）。
MinerU 的坐标只到「行/表格」，逐字框是按字宽估算的，所以**不算 `ink`**——
C5c 的打码像素兜底在 MinerU 模式下不生效（同 PaddleOCR-VL），靠文字本身判断。
换后端后旧任务结果不会变，要看新结果得重新跑一遍。

**一页拼了多张截图怎么办**：页内每张「截图级」图块（面积占页 ≥6%）都会单独识别，
结果按页合并；不会只识面积最大的那一张。

**要不要先把图放大再识别**：默认会按结果自适应。先按原始像素识别，如果行数 < 8
或字符 < 80（典型是手机竖屏截图里的小字），才放大 2 倍重来一次，并取字符更多的那次；
已经够清晰的图（如 1920×1080 桌面截图）不会被放大，避免白花时间。
`ZSAUDIT_OCR_UPSCALE=0` 可关掉重试，`=2` 可强制固定倍数。

---

## 它能查出什么

规则分七个族，共 27 条；下表是能落成「可整改结论」的部分：

| 族 | 检查项 | 典型结论 |
|---|---|---|
| **A 材料组织** | 分册是否齐全、单册页数、封面要素、PDF 书签、目录颗粒度、书签页码越界 | 「目录不可跳转」「单册 738 页超上限」 |
| **B 三段式结构** | 每个条款块是否有「实现方式说明 + 截图 + 截图说明」 | 「3.2 病房护理 缺实现方式说明」 |
| **C 截图合规** | 局部裁剪 / 条带截图、缺院名标识、缺时间、测试账号、隐私未脱敏、关联标识缺失、环境残留（地址栏、桌面、DevTools）、分辨率 | 「130/408 页截图疑似局部裁剪」 |
| **D 一致性** | 申请单号/报告单号无法配对、病案号不唯一、药品单价冲突、参考范围两端不一致、统计期不足 30 天 | 「同一药品两个单价」「统计期仅 12 天」 |
| **E 覆盖与闭环** | 基本项缺材料、选择项达标数不足、危急值闭环缺环节、非数据科室共享 | 「基本项 3.1 无对应材料」 |
| **F 自查残留** | 草稿 / 待补充 / TODO 字样 | 「第 88 页残留『待补充』」 |
| **S 标准专属** | 4S：要求清单、材料缺项、应用范围佐证、比例门槛、缺截图、缺统计区间<br>2025：指标清单、门槛关键词自查 | 「11 基层医师指导 未见材料（4 级基本项）」 |

### 两条设计原则（避免「看着像问题」的误报）

1. **泛词不单独定罪。** 「测试」在材料里有大量专业用法（等保测评方法、渗透测试、
   测试环境），只有落在「账号 / 数据」这类宾语上才算痕迹；「应用范围」也不要求
   材料写出「有应用」三个字，给出用量（`共接收院前预警 186 例`、`日均推送 3,400 条`）
   同样成立，报告里会写明**凭什么认定**。
2. **每条结论必须可回溯。** 问题都带页码、原文摘录，截图类还会把证据页嵌进报告
   并画红框。规则层的 message 里不写「疑似有问题」，而是写清楚判据和实测值
   （`62% < 80%`、`130/408 页`）。

---

## 评分怎么算

- **只有规则层参与评分**。满分 100，按「必改 / 高风险 / 提示」三档扣分，
  分档对应「不建议提交 / 需整改 / 小修后可提交 / 可提交」。
- **AI 层结论单列**，不扣分、不影响结论档位，只作为修改建议。
- 「必改」是硬伤级（例如材料里出现测试账号、关键基本项整节缺失），
  一条就足以压垮整份材料，所以判定上刻意保守：宁可少报，不可误杀。

---

## 可选的 AI 语义层

规则层判不了「这段话到底证明了什么」，这部分可以接一个**你自己的**
OpenAI 兼容模型服务（vLLM / Ollama / LM Studio / GPUStack / 任意网关）。
**默认关闭**，不配置完全不影响规则层。

```bash
export AUDIT_LLM_BASE_URL="http://127.0.0.1:8000/v1"
export AUDIT_LLM_API_KEY="sk-..."          # 本地服务可留空
export AUDIT_LLM_MODEL="qwen2.5-14b-instruct"
export AUDIT_LLM_ENABLED=1
python app.py
```

也可以直接改 `rules/ai.yaml`（环境变量优先级更高，方便容器里注入而不把密钥写进仓库）。
AI 层做的事：

- **L1 说明质量**：截图说明是否只复述界面标题、有没有操作路径；
- **L2 纸质搬家**：材料是不是把纸质病历扫描件搬进了系统；
- **L3 功能点覆盖**：标准要求的功能点在材料里有没有证据（4S 走累计口径）；
- **L4 危急值闭环**：报告 → 接收 → 处置 → 记录，缺哪一环。

建议用**指令微调且支持 JSON 输出**的模型；带思维链的模型容易污染 JSON 解析。
结果按 `sha256(模型 + system + prompt)` 落盘缓存，同一材料重跑结论完全一致。

---

## 目录结构

```
.
├── app.py                 本地 Web 服务（FastAPI）
├── cli.py                 命令行入口（批处理 / 嵌入流程）
├── core/
│   ├── pdfdoc.py          PDF 解析：文字层 + 图像块 + 截图页 OCR
│   ├── ocr.py             离线 OCR 适配层（Windows 系统 OCR / PaddleOCR / 远程 VL、MinerU，自动选）
│   ├── rules.py           规则引擎：A—F + S 七族 27 条
│   ├── std2025.py         2025 版标准加载与要求构造
│   ├── std4s.py           智慧服务标准加载、累计口径、应用范围佐证判定
│   ├── clauselib.py       2018 版条款库加载
│   ├── ai_rules.py        AI 语义层（L1—L4），可选
│   ├── llm.py             OpenAI 兼容客户端（重试、缓存、并发）
│   ├── engine.py          任务编排：解析 → 规则 → AI → 落盘
│   ├── report.py          HTML 报告 + Excel 清单
│   └── models.py          数据结构（Doc / Page / Line / Finding / Evidence）
├── rules/
│   ├── rules.yaml         规则阈值与词表（业务人员可直接改）
│   ├── ai.yaml            AI 配置（默认关闭）
│   └── standard_*.json    三套标准的结构化条款包
├── static/index.html      前端单页
├── samples/               示例材料生成脚本（虚构数据）
├── tools/                 标准原文解析脚本（docx / 表格 / OCR）
├── docs/standards/        标准核验笔记：官方来源、解析坑、自校验结果
├── tests/                 冒烟 + 最小反例 + OCR/清晰度/完整性测试（都不依赖真实材料）
├── requirements.txt       跨平台依赖
├── requirements-ocr-windows.txt   Windows 系统 OCR（可选）
└── requirements-ocr-paddle.txt    PaddleOCR（Linux/macOS，可选）
```

---

## 配置

`rules/rules.yaml` 是给业务人员用的，改完重启生效：页数上限、统计期最小天数、
截图宽高比、OCR 面积阈值、词表（测试账号 / 环境残留 / 医院名 / 共享科室…）。
阈值都写了注释说明为什么取这个值。

---

## 数据安全

这类材料含患者信息与院内部系统截图，所以本项目的默认取向是**不出本机**：

- 解析、规则判定、报告生成全部在本地完成，**不请求任何外部服务**；
- 只有你显式启用 AI 层时才会把**条款块的文字摘录**发给**你自己配置**的模型服务
  （图片不会外发；仍然建议先脱敏或使用院内部署的模型）；
- 上传材料落在 `data/uploads/`，任务中间产物在 `data/jobs/`，均被 `.gitignore` 排除；
  审完可直接删除整个 `data/` 目录。

提交 issue 或 PR 时，**不要附带真实医院材料**。需要复现问题时，用
`samples/make_sample.py` 生成的材料，或自行构造最小样例。

### 接口层的默认防护（单机版）

服务默认只监听 `127.0.0.1`，且按「本机也可能有恶意网页在跑」来设防：

| 防护 | 做法 |
|---|---|
| 只认本机 Host | 校验 `Host` 头（`127.0.0.1` / `localhost` / `::1`），挡 DNS rebinding —— 外部域名解析到 127.0.0.1 也读不到接口 |
| 上传文件名收口 | 只取 basename，`../../../x.pdf` 这类会被剥成 `x.pdf`，不会写到 `data/` 之外 |
| 体积与数量上限 | `ZSAUDIT_MAX_UPLOAD_MB`（默认 300）、`ZSAUDIT_MAX_FILES`（默认 40），超限直接拒 |
| 响应头 | `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`、`Cross-Origin-Resource-Policy: same-origin` |
| 无 CORS | 不返回跨域许可头，浏览器里的第三方站点读不到结果 |

**注意**：本项目**没有登录鉴权**，设计上只给单人在本机用。用 Docker 或 `HOST=0.0.0.0`
把端口暴露到内网/公网前，必须自己在前面套一层反向代理做认证与访问控制，
否则等于把「上传任意 PDF 并读写任务目录」的能力开放给网络。

---

## 已知限制

| 限制 | 说明 |
|---|---|
| OCR 依赖本机后端 | Windows 用系统自带引擎（零依赖）；Linux/macOS 需 `pip install -r requirements-ocr-paddle.txt`（PaddleOCR），离线环境还要预置模型 |
| 依赖 PDF 版式 | 扫描件（无文字层）必须 OCR，否则只能读到页眉页脚 |
| 智慧服务累计口径 | 4S 的功能点覆盖率天然低（一个条款块 vs 161 条要求），因此 AI-2 在 4S 下只出提示，不升高风险 |
| 标准条款包非原文替代 | `rules/*.json` 是结构化摘录，判定以官方正式文本为准，见 [NOTICE](NOTICE) |
| 不做自动打标签/评审结论 | 工具给的是「材料层面的问题」，不替代专家对功能实质的判断 |

---

## 参与贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。最需要的两类贡献：

1. **减少误报**：拿真实材料跑出「明显不该报的结论」，把原文那句话提成 issue，
   我们按同样的证据口径收窄规则；
2. **接入新标准**：`core/std4s.py` 是一个完整的「新标准接入」范例
   （官方原件解析 → 累计口径 → 门槛与佐证判定），照它加一套即可。

---

## 许可证

代码以 [MIT](LICENSE) 发布。随包附带的标准结构化数据、第三方依赖许可见 [NOTICE](NOTICE)。

> PyMuPDF 采用 AGPL-3.0：若你把它作为对外网络服务提供且不愿开源自己的修改，
> 请购买 Artifex 商业许可或替换 PDF 解析库。本项目的 MIT 仅覆盖自身代码。

---

## English

**RatingDoc Audit** is a local-first self-check tool for Chinese hospital
accreditation submissions (EMR application-level grading, Smart Medical grading,
and Smart Service / 4S grading). Point it at the hundreds of pages of PDF a
hospital is about to submit, and it reports what a reviewer would reject:
missing branches, cropped screenshots, test accounts, unpaired report numbers,
statistics windows shorter than 30 days, missing clauses, and projects with no
evidence of actual use.

Every finding carries a page number and a verbatim excerpt, so it can be fixed
directly. Outputs: an HTML report (with annotated evidence pages), an Excel
remediation list, and raw JSON. Everything runs offline; no data leaves the
machine. An optional LLM layer (bring your own OpenAI-compatible endpoint,
off by default) only adds advisory notes and never affects the score.

Requires Python 3.10+. `pip install -r requirements.txt && python app.py`.
Windows optional OCR: `pip install -r requirements-ocr-windows.txt`.
Linux/macOS optional OCR: `pip install -r requirements-ocr-paddle.txt`.
Licensed under MIT — see [LICENSE](LICENSE) and [NOTICE](NOTICE).

Standards texts are published by Chinese health authorities; the structured
extracts under `rules/` are for compliance self-check only. This project is not
affiliated with, or endorsed by, any accreditation body.
