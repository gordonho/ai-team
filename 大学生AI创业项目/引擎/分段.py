# -*- coding: utf-8 -*-
"""分段解析：真实高校报销单一张表里有几套语义不同的表头，全局取第一个命中必然出错。

两代判据：sheet 里有「出差人职称」= 新版结构化；没有 = 旧版手工单。
旧版整单无级别信息，注定只能判到存疑，不试图推档位。
"""
import re
from decimal import Decimal, InvalidOperation

费用科目名单 = {"住宿费", "伙食补助", "交通补助", "市内交通费", "交通费", "旅馆费",
                "邮费及长途电话费", "会议费", "其它费用", "其他费用"}


def _n(s):
    return re.sub(r"[\s　]+", "", str(s or "")).replace("：", ":")


def _行(行):
    return [_n(x) for x in 行]


def 判代(二维表):
    """返回 '新版' / '旧版' / None。"""
    全 = "".join(_n(x) for r in 二维表[:8] for x in r)
    if "出差人职称" in 全 or "职务职称" in 全:
        return "新版"
    全表 = "".join(_n(x) for r in 二维表 for x in r)
    if "差旅费小计" in 全表 or "单据张数" in 全表:
        return "旧版"
    return None


def 找行程段(二维表):
    """锚：「出发城市」与「到达城市」同时出现在同一行。返回 (表头行号, 列索引 dict)"""
    for i, r in enumerate(二维表):
        cells = _行(r)
        if "出发城市" in cells and "到达城市" in cells:
            列 = {}
            for j, c in enumerate(cells):
                if c in ("出发日期", "出发城市", "到达日期", "到达城市", "交通工具", "金额"):
                    列[c] = j
            return i, 列
    return None, None


def 找费用段(二维表, 起始行=0):
    """锚：一行同时有「人数」「天数」，且其后若干行首列落在费用科目名单里。"""
    for i, r in enumerate(二维表):
        if i < 起始行:
            continue
        cells = _行(r)
        if "人数" in cells and "天数" in cells:
            # 验证下面确实跟着费用科目
            j = i + 1
            命中 = 0
            while j < len(二维表) and 命中 < 2 and j < i + 10:
                首 = _行(二维表[j])[0] if _行(二维表[j]) else ""
                if 首 in 费用科目名单:
                    命中 += 1
                j += 1
            if 命中 >= 2:
                列 = {}
                for k, c in enumerate(cells):
                    if c in ("其他费用项", "费用项目", "项目", "人数", "天数", "备注说明", "金额"):
                        列[c] = k
                if "其他费用项" not in 列:
                    for k, c in enumerate(cells):
                        if c in ("费用项目", "项目"):
                            列["其他费用项"] = k
                            break
                return i, 列
    return None, None


键值标签 = ("出差人姓名", "出差人职称", "职务职称", "校外人员请备注", "出差事由",
            "出差人员名单", "出差城市", "出差单位", "总费用估计", "经费项目")


def 抽旧版小计(二维表):
    """旧版手工单：小计区「科目 | 单据张数 | 金额」横向铺开，每科目两列。

    旧版没有独立科目列，科目靠小计区行位置表达，只能按 2 列一组切。
    返回 [{科目, 张数, 金额}]。找不到小计区返回 []。
    """
    出 = []
    for i, r in enumerate(二维表):
        norm = _行(r)
        if not any(c in ("差旅费小计", "小计") for c in norm):
            continue
        科目行 = _行(二维表[i + 1]) if i + 1 < len(二维表) else []
        值行 = _行(二维表[i + 2]) if i + 2 < len(二维表) else []
        if not 科目行 or not 值行:
            continue
        科目标 = [c for c in 科目行 if c and c not in ("合计",) and not c.startswith("单据")]
        列们 = [j for j, c in enumerate(科目行) if c and c not in ("合计",) and not c.startswith("单据")]
        for k, j in enumerate(列们):
            科目 = 科目行[j]
            # 该科目占两列：j = 张数，j+1 = 金额；末科目可能有偏移
            def 取(idx):
                if idx < len(值行):
                    v = 值行[idx].replace(",", "").strip()
                    try:
                        d = Decimal(v)
                        return int(d) if d == d.to_integral_value() else d
                    except Exception:
                        return None
                return None
            nxt = 列们[k + 1] if k + 1 < len(列们) else len(值行) - 1
            张数 = 取(j + 1) if nxt - j >= 2 else 取(j)
            金额 = 取(j + 2) if nxt - j >= 2 else 取(j + 1)
            出.append({"科目": 科目, "张数": 张数, "金额": 金额})
        break
    return 出


def 抽竖向键值(二维表, 截止行):
    """「A列标签 + 右侧值」区，或「标签:值」同格写法。

    注意：空模板里值格全空，抽不到东西是正常的——这不是解析失败，
    是「这张单子还没填」。返回 {} 时调用方应报告「单据未填」，不能报「结构不认识」。
    """
    出 = {}
    for r in 二维表[:截止行]:
        cells = [str(x) for x in r]
        norm = _行(r)
        for j, c in enumerate(norm):
            if not c:
                continue
            # 写法一：标签与值同格（「标签:值」），或标签后紧跟非空右邻格
            if c in 键值标签:
                右 = _n(cells[j + 1]) if j + 1 < len(cells) else ""
                if 右:
                    出[c] = cells[j + 1].strip()
                continue
            for 标签 in 键值标签:
                if c.startswith(标签):
                    余 = cells[j][cells[j].find(标签) + len(标签):].lstrip(":： )）")
                    if _n(余):
                        出[标签] = 余.strip()
                    break
    return 出


def 抽行程数据(二维表, 表头行, 列):
    """行程段表头下面第一行有值的，就是实际行程。空模板返回 {}。"""
    出 = {}
    for i in range(表头行 + 1, len(二维表)):
        r = [str(x) for x in 二维表[i]]
        if not any(_n(x) for x in r):
            continue
        for 键, j in 列.items():
            出[键] = r[j].strip() if j < len(r) and r[j].strip() else None
        return 出
    return {}


def 抽费用行(二维表, 表头行, 列):
    """费用段：每行首列是科目名，按列索引取值。返回 [{科目, 人数, 天数, 金额, 备注}]"""
    出 = []
    i = 表头行 + 1
    项目列 = 列.get("其他费用项", 0)
    while i < len(二维表):
        cells = [str(x) for x in 二维表[i]]
        norm = _行(二维表[i])
        首 = norm[项目列] if 项目列 < len(norm) else ""
        if 首 not in 费用科目名单:
            if 首 and ("总计" in 首 or "填报说明" in 首 or "合计" in 首):
                break
            i += 1
            continue
        def 取(k):
            j = 列.get(k)
            if j is None or j >= len(cells):
                return None
            v = str(cells[j]).strip()
            return v or None
        def 数(v):
            if not v:
                return None
            v = str(v).replace(",", "").replace("￥", "").replace("¥", "").strip()
            try:
                d = Decimal(v)
                return int(d) if d == d.to_integral_value() else d
            except InvalidOperation:
                return None
        出.append({"科目": 首, "人数": 数(取("人数")), "天数": 数(取("天数")),
                   "金额": 数(取("金额")), "备注": 取("备注说明")})
        i += 1
    return 出


def 抽总计(二维表, 费用段表头行):
    """总计行：首列以「总计」开头。金额取该行最右非空格。返回 Decimal 或 None。"""
    for i in range(费用段表头行, len(二维表)):
        norm = _行(二维表[i])
        if norm and norm[0].startswith("总计"):
            原 = [str(x).strip() for x in 二维表[i]]
            for v in reversed(原):
                v2 = v.replace(",", "").replace("￥", "").replace("¥", "").strip()
                if not v2:
                    continue
                try:
                    return Decimal(v2)
                except InvalidOperation:
                    continue
    return None


def 核对总计(二维表, 费用段表头行, 费用行):
    """明细合计与总计比对。返回 (总计, 明细合计, 是否一致 or None=无法核对)。

    这类单子财务就是靠这个拦人的：差一分就要退回。
    """
    总 = 抽总计(二维表, 费用段表头行)
    明细 = sum((r["金额"] for r in 费用行 if r["金额"] is not None), Decimal("0"))
    if 总 is None:
        return None, 明细, None
    if not 费用行 or all(r["金额"] is None for r in 费用行):
        return 总, 明细, None      # 明细未填，不构成矛盾
    return 总, 明细, (总 == 明细)
