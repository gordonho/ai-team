# -*- coding: utf-8 -*-
"""输入解析：把报销单（Excel / CSV）读成 check.py 的数据结构。
铁律：解析层不判断能不能报，只负责「读到了什么」+「读不懂的地方标出来」。
解析不确定的地方一律进 解析告警，不猜。
"""
import csv, re
from datetime import date
from decimal import Decimal, InvalidOperation
from check import 票据, 报销单

# 表头同义词表：各校报销单模板差异极大，这里做归并
表头同义 = {
    "类型": ["费用类型", "科目", "费用科目", "报销项目", "项目"],
    "金额": ["金额", "金额(元)", "金额（元）", "报销金额"],
    "天数": ["天数", "住宿天数", "日历天数"],
    "人数": ["人数", "住宿人数"],
    "单价": ["单价", "日均价", "间/天单价"],
    "有发票": ["发票", "是否有发票", "发票齐全"],
    "公务卡": ["公务卡", "公务卡刷卡", "公务卡记录"],
    "座位等级": ["座位等级", "舱位", "席别", "座席等级"],
}

# 高校把「市内交通费」拆成两科，省级办法只有一科，不得合并
交通分科 = {"交通补助": "交通补助", "市内交通费": "市内交通"}

必备 = ["报销人职级", "目的地省份", "出发日", "返程日"]


def _规范化(s):
    if s is None:
        return ""
    return re.sub(r"[\s　]+", "", str(s)).replace("：", ":")


def _找列(表头, 目标):
    """在表头里找同义列，返回索引或 None。"""
    候选 = set(表头同义.get(目标, [])) | {目标}
    for i, h in enumerate(表头):
        if _规范化(h) in {_规范化(c) for c in 候选}:
            return i
    return None


def _金额(v):
    if v is None or _规范化(v) == "":
        return None
    try:
        return Decimal(str(v).replace(",", "").replace("￥", "").replace("¥", "").strip())
    except InvalidOperation:
        return None


def _整数(v):
    if v is None or _规范化(v) == "":
        return None
    m = re.search(r"\d+", str(v))
    return int(m.group()) if m else None


def _日期(v):
    if v is None:
        return None
    s = str(v).strip()
    s = s.split(" ")[0].split("T")[0]
    s = s.replace("/", "-").replace(".", "-").replace("年", "-").replace("月", "-").replace("日", "")
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})$", s)
    if not m:
        return None
    y, mo, d = map(int, m.groups())
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return None


def _布尔(v, 默认=None):
    if v is None or _规范化(v) == "":
        return 默认
    s = _规范化(v).lower()
    if s in {"是", "有", "y", "yes", "true", "1", "齐全", "√"}:
        return True
    if s in {"否", "无", "n", "no", "false", "0", "×", "缺失"}:
        return False
    return 默认


def 读CSV(路径):
    """返回 (报销单, 告警列表)。"""
    告警 = []
    with open(路径, encoding="utf-8-sig", newline="") as f:
        行 = list(csv.reader(f))
    if not 行:
        return None, ["文件为空"]

    # 前 15 行里找表头行（含「金额」或「类型」的行）
    for hi in range(min(15, len(行))):
        表头 = 行[hi]
        if _找列(表头, "金额") is not None and _找列(表头, "类型") is not None:
            break
    else:
        return None, ["前 15 行里找不到含「金额」和「类型」的表头行"]

    数据行 = 行[hi + 1:]
    列 = {k: _找列(表头, k) for k in 表头同义}

    # 单据级字段：从表头右侧单元格或第一行数据里抠
    # 键值对式表头：同一行里可能有多个「标签,值,标签,值」
    单据字段 = {}
    for r in 行[:hi]:
        规范化行 = [_规范化(x) for x in r]
        for k in 必备 + ["目的地城市", "报销人", "单位", "有审批单",
                        "会议主办方安排食宿", "其他单位负担交通住宿"]:
            if k in 单据字段:
                continue
            候选名 = {_规范化(k)} | {_规范化(c) for c in 表头同义.get(k, [])}
            for i, 格 in enumerate(规范化行):
                if 格 in 候选名 and i + 1 < len(r) and 规范化行[i + 1] and 规范化行[i + 1] not in 候选名:
                    单据字段[k] = r[i + 1]
                    break
    # 特殊交通工具声明：整行写成「城市间往返选择特殊交通工具（…）的说明：自驾」，标签与值同格
    for r in 行[:hi]:
        合并 = "".join(_规范化(x) for x in r)
        if "特殊交通工具" in 合并 and "：" in 合并 or ":" in 合并:
            原文 = "".join(str(x) for x in r if _规范化(x))
            if "说明" in 原文:
                值 = 原文.split("说明")[-1].lstrip("：:)） ")
                if _规范化(值):
                    单据字段["特殊交通工具声明"] = 值
            break

    # 兜底：单据字段区找不到时，看数据行里有没有
    for k in 必备:
        if k not in 单据字段:
            ci = _找列(表头, k)
            if ci is not None and 数据行 and len(数据行[0]) > ci:
                单据字段[k] = 数据行[0][ci]

    票据列 = []
    for r in 数据行:
        if not any(_规范化(x) for x in r):
            continue
        类型 = r[列["类型"]] if 列["类型"] is not None and len(r) > 列["类型"] else ""
        if not _规范化(类型):
            continue
        def 取(k):
            i = 列[k]
            return r[i] if i is not None and len(r) > i else None
        金 = _金额(取("金额"))
        if 金 is None:
            告警.append(f"第 {hi + 数据行.index(r) + 1} 行「{类型}」金额读不出，已跳过")
            continue
        类型名 = _规范化(类型)
        for 原, 归 in 交通分科.items():
            if 类型名.startswith(原):
                类型名 = 归
                break
        票据列.append(票据(
            类型=类型名,
            金额=金,
            天数=_整数(取("天数")),
            人数=_整数(取("人数")),
            单价=_金额(取("单价")),
            有发票=_布尔(取("有发票"), 默认=None),
            公务卡=_布尔(取("公务卡"), 默认=None),
            座位等级=(_规范化(取("座位等级")) or None),
        ))

    # 必备字段缺失 → 告警
    for k in 必备:
        if not _规范化(单据字段.get(k)):
            告警.append(f"单据级字段「{k}」缺失，后续判定会因此中断")

    出发 = _日期(单据字段.get("出发日"))
    返程 = _日期(单据字段.get("返程日"))
    if 单据字段.get("出发日") and not 出发:
        告警.append(f"出发日「{单据字段.get('出发日')}」无法识别为日期")
    if 单据字段.get("返程日") and not 返程:
        告警.append(f"返程日「{单据字段.get('返程日')}」无法识别为日期")

    单 = 报销单(
        单位=_规范化(单据字段.get("单位")) or "未填",
        报销人职级=_规范化(单据字段.get("报销人职级")) or "未填",
        目的地省份=_规范化(单据字段.get("目的地省份")) or "未填",
        目的地城市=_规范化(单据字段.get("目的地城市")) or "未填",
        出发日=出发 or "1970-01-01",
        返程日=返程 or "1970-01-01",
        有审批单=_布尔(单据字段.get("有审批单"), 默认=None),
        会议主办方安排食宿=_布尔(单据字段.get("会议主办方安排食宿"), 默认=False),
        其他单位负担交通住宿=_布尔(单据字段.get("其他单位负担交通住宿"), 默认=False),
        特殊交通工具声明=(_规范化(单据字段.get("特殊交通工具声明")) or None),
        票据=票据列,
    )
    return 单, 告警


def 读Excel(路径, 表名=None):
    """Excel 走 openpyxl，转成二维表后复用 CSV 逻辑。"""
    import openpyxl
    wb = openpyxl.load_workbook(路径, data_only=True)
    ws = wb[表名] if 表名 else wb.active
    行 = [[c for c in row] for row in ws.iter_rows(values_only=True)]
    # 写临时 CSV 复用（保持同一套解析口径，避免两套逻辑漂移）
    import tempfile, os
    fd, tmp = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        for r in 行:
            w.writerow(["" if c is None else c for c in r])
    try:
        return 读CSV(tmp)
    finally:
        os.unlink(tmp)


def 读XLS(路径, 表名=None):
    """旧版 .xls 走 xlrd（openpyxl 读不了 BIFF 格式）。高校手工单多是这一代。"""
    import xlrd
    wb = xlrd.open_workbook(路径)
    sh = wb.sheet_by_name(表名) if 表名 else wb.sheet_by_index(0)
    行 = [[sh.cell_value(r, c) for c in range(sh.ncols)] for r in range(sh.nrows)]
    import tempfile, os
    fd, tmp = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        for r in 行:
            w.writerow(["" if c is None else c for c in r])
    try:
        return 读CSV(tmp)
    finally:
        os.unlink(tmp)


def 读任何(路径):
    low = 路径.lower()
    if low.endswith((".xlsx", ".xlsm")):
        return 读Excel(路径)
    if low.endswith(".xls"):
        return 读XLS(路径)
    return 读CSV(路径)
