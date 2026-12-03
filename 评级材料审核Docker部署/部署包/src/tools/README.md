# 标准解析工具（可选）

`rules/` 下的 `standard_*.json` 已经生成好，**日常使用不需要跑这些脚本**。
只有在以下情况才需要：

- 标准原文有修订，要重新生成条款包；
- 想核对某个字段到底怎么来的（脚本里记录了每条解析规则与踩过的坑）；
- 接一套新标准，想照着改。

## 前置：自备官方原件

脚本读取的是**你自己下载的官方文件**，仓库不附带标准原文（版权归发布机构）。
按脚本头部注释里的路径放好，例如：

```
data/std2025_src/        2025 版：官方 PDF / 附表截图
data/std4s_src/          4S：官方 docx（国卫办医函〔2019〕236 号附件）
```

`data/` 已在 `.gitignore` 里排除，不会被提交。

## 脚本对照

| 脚本 | 作用 | 产出 |
|---|---|---|
| `parse_std4s_docx.py` | 解析 4S 官方 **docx**（含 18 张表格，无 OCR 误差） | `rules/standard_4s.json`、`standard_4s_items.json` |
| `parse_std2025_table.py` | 解析 2025 版附表（角色 × 项目矩阵） | `rules/standard_2025.json`、`standard_2025_items.json` |
| `ocr_std2025.py` / `ocr_std2025_codes.py` | 对扫描件做分页 OCR、提取条款编号坐标 | `data/std2025_src/pages/*`、`codes/*` |
| `build_clause_lib.py` | 由 2018 版条款表生成条款库 | `rules/clause_lib.json/xlsx`、`clause_points.json` |
| `build_clause_lib_2025.py` | 2025 版条款库构建（辅助） | 同上（2025 口径） |

## 两条硬规矩

1. **必须用官方原件**，不要拿第三方解读拼凑；
2. **必须自校验**：脚本用标准自身给出的数字做硬核对（例如 4S 附件 2 里
   各级的基本项数量 4/6/8/9/9、功能点总数），对不上就直接退出，
   不允许把错数据带进主流程。

解析过程中踩过的坑（合并单元格、共享表格、OCR 错字）都写在
`docs/standards/` 的核验笔记与脚本注释里，改之前建议先读。
