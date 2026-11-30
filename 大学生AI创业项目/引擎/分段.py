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


def _含(cells, 词):
    """单元格包含判定。OCR 会把相邻单元格的文字挤进一格（「出发日期 出发城市」），
    所以锚点不能用相等，要用包含。"""
    return any(词 in c for c in cells)


def _找格(cells, 词):
    """先找完整匹配的格子，再退回包含匹配。

    OCR 会把两个表头词挤进同一格（「人数 备注说明」），
    先认完整匹配的，才不会把「人数」认到隔壁那格里去。
    """
    for j, c in enumerate(cells):
        if c.strip() == 词:
            return j
    for j, c in enumerate(cells):
        if 词 in c:
            return j
    return None


def 找行程段(二维表):
    """锚：「出发城市」与「到达城市」同时出现在同一行。返回 (表头行号, 列索引 dict)"""
    for i, r in enumerate(二维表):
        cells = _行(r)
        if _含(cells, "出发城市") and _含(cells, "到达城市"):
            列 = {}
            for 词 in ("出发日期", "出发城市", "到达日期", "到达城市", "交通工具", "金额"):
                j = _找格(cells, 词)
                if j is not None:
                    列[词] = j
            return i, 列
    return None, None


def 找费用段(二维表, 起始行=0):
    """锚：一行同时有「人数」「天数」，且其后若干行首列落在费用科目名单里。"""
    for i, r in enumerate(二维表):
        if i < 起始行:
            continue
        cells = _行(r)
        if _含(cells, "人数") and _含(cells, "天数"):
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
                for 词 in ("其他费用项", "费用项目", "项目", "人数", "天数", "备注说明", "金额"):
                    k = _找格(cells, 词)
                    if k is not None and 词 not in 列:
                        列[词] = k
                if "其他费用项" not in 列:
                    for 词 in ("费用项目", "项目"):
                        k = _找格(cells, 词)
                        if k is not None:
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
    """行程段表头下面有值的行，就是实际行程。空模板返回 {}。

    OCR 读图时同一张表的列位会整体偏移一格（表头在 j 列、数据在 j±1 列），
    所以按「列位最近邻」取值，并允许一列差距；Excel 表头列位准确时
    最近邻自然就落在同一列，行为不变。
    """
    def 值(r, j):
        return r[j].strip() if j < len(r) else ""

    def 是日期(v):
        return bool(re.search(r"\d{4}\s*[-/年]\s*\d{1,2}", v))

    非城市词 = ("高铁", "飞机", "火车", "汽车", "轮船", "动车", "大巴", "自驾",
                "出租车", "网约车", "金额", "备注")

    def 是城市(v):
        v = v.strip()
        return (2 <= len(v) <= 8 and not any(ch.isdigit() for ch in v)
                and not any(w in v for w in 非城市词))

    def 取(r, j, 校验):
        for 偏 in (0, 1, -1, 2, -2):
            k = j + 偏
            v = 值(r, k)
            if v and 校验(v):
                return v
        return None

    def 是工具(v):
        v = v.strip()
        return bool(v) and not any(ch.isdigit() for ch in v) and len(v) <= 8

    校验 = {"出发日期": 是日期, "到达日期": 是日期,
            "出发城市": 是城市, "到达城市": 是城市,
            # 交通工具不能是纯数字，否则「金额」那格的 553 会被吸到这一列
            "交通工具": 是工具,
}
    出 = {键: None for 键 in 列}
    # 行程数据可能散在表头下 2–3 行（OCR 把一行表格拆成多行），
    # 所以逐列独立找第一个合格值，而不是整行一起取。
    找到 = False
    for i in range(表头行 + 1, min(表头行 + 5, len(二维表))):
        r = [str(x) for x in 二维表[i]]
        if not any(_n(x) for x in r):
            continue
        for 键, j in 列.items():
            if 出[键] is None:
                v = 取(r, j, 校验.get(键, lambda v: bool(v)))
                if v:
                    出[键] = v
                    找到 = True
    return 出 if 找到 else {}


def 抽费用行(二维表, 表头行, 列):
    """费用段：每行首列是科目名，按列索引取值。返回 [{科目, 人数, 天数, 金额, 备注}]

    三种现实都要扛得住：
    ① Excel 直读：一格一值，列位准确，空格就是没填；
    ② OCR 读图：数字跟表头错 1–2 列，科目名和数字被拆到上下两行；
    ③ OCR 粘连：第一个科目名直接粘进表头那格。
    策略：先按列位取，取不到只做「同一行 ±2 列的同类取值」，
    绝不跨行跳列捞——跨行抄数字会把金额抄成天数，这是实测踩过的坑。
    """
    出 = []
    项目列 = 列.get("其他费用项", 0)

    def 数(v):
        if v is None:
            return None
        v = str(v).replace(",", "").replace("￥", "").replace("¥", "").strip()
        if not v:
            return None
        try:
            d = Decimal(v)
            return int(d) if d == d.to_integral_value() else d
        except InvalidOperation:
            return None

    def 同行(cells, k, 允许文字=True):
        j0 = 列.get(k)
        if j0 is None:
            return None
        # 科目列里那格写的是科目名，不能被当成备注/金额读走
        保 = {项目列}
        for 偏 in (0, 1, -1, 2, -2):
            m = j0 + 偏
            if not (0 <= m < len(cells)) or m in 保:
                continue
            v = str(cells[m]).strip()
            if not v:
                continue
            if k in ("金额", "人数", "天数"):
                if 数(v) is not None:
                    return v
                continue
            if k == "备注说明" and 数(v) is not None and 偏 != 0:
                continue        # 备注列偏置探到的是金额，不是备注
            return v if 允许文字 else None
        return None

    # OCR 常把第一个科目名粘进表头那格（「其他费用项 住宿费需体现入住人数」）。
    # 把它拆回来补一行，否则第一个科目直接丢掉。
    # 注意「其他费用项」是表头词，不是科目——按「整词出现且不是表头词本身」判，
    # 否则会把表头切成「其他费用」+「项」。
    表 = list(二维表)
    头格 = str(表[表头行][项目列]) if 项目列 < len(表[表头行]) else ""
    # 表头词先扣掉，剩下的才是粘进来的东西。
    # 注意顺序：必须先扣长的「其他费用项」，否则它会被短的「其他费用」吃掉，剩个「项」。
    纯表头 = True
    for 表头词 in ("其他费用项", "费用项目"):
        if 头格.strip() == 表头词:
            头格 = ""
        elif 头格.startswith(表头词):
            头格 = 头格[len(表头词):].strip()
    for 名 in sorted(费用科目名单, key=len, reverse=True):
        if 名 not in 头格:
            continue
        # 「其他费用项」是表头词，不是科目：先把它扣掉再找
  
        if 头格.strip() == 名:
            头格 = ""   # 整格就是表头词本身，没粘东西
            break
        下一行首 = ""
        if 表头行 + 1 < len(表):
            nxt = _行(表[表头行 + 1])
            下一行首 = nxt[项目列] if 项目列 < len(nxt) else ""
        if 下一行首 in 费用科目名单:
            break   # 下一行已经是科目行，表头没粘东西
        剩 = 头格.replace(名, "", 1).strip()
        新行 = [""] * max(项目列 + 1, (列.get("备注说明") or 0) + 1)
        新行[项目列] = 名
        if 剩 and 列.get("备注说明") is not None:
            新行[列["备注说明"]] = 剩
        表.insert(表头行 + 1, 新行)
        break

    i = 表头行 + 1
    while i < len(表):
        norm = _行(表[i])
        首 = norm[项目列] if 项目列 < len(norm) else ""
        if 首 not in 费用科目名单:
            if 首 and ("总计" in 首 or "填报说明" in 首 or "合计" in 首):
                break
            i += 1
            continue

        cells = [str(x) for x in 表[i]]
        本条 = {"科目": 首,
                "人数": 数(同行(cells, "人数")),
                "天数": 数(同行(cells, "天数")),
                "金额": 数(同行(cells, "金额")),
                "备注": 同行(cells, "备注说明")}

        # OCR 拆行：本行金额空、下一行首列不是科目 → 数字在下行，且下行
        # 只在「同行取不到金额」时才允许看，避免把下一科目的数字抄过来。
        if i + 1 < len(表) and 本条["金额"] is None:
            下 = [str(x) for x in 表[i + 1]]
            下首 = _行(表[i + 1])[项目列] if 项目列 < len(下) else ""
            if 下首 not in 费用科目名单:
                下金额 = 数(同行(下, "金额"))
                if 下金额 is not None:
                    本条["金额"] = 下金额
                    for k in ("人数", "天数"):
                        if 本条[k] is None:
                            本条[k] = 数(同行(下, k))
                    if 本条["备注"] is None:
                        本条["备注"] = 同行(下, "备注说明")
                    i += 1        # 下行已被吸收
        # 人数与天数被读反：天数 >= 人数，否则互换。
        # 但「1 人 + 空天数」被读成「1 人 + 1 天」时两边相等，换不了，
        # 所以一并看：天数等于人数、且原表头那格本来是空的 → 撤销天数。
        天数列 = 列.get("天数")
        if 天数列 is not None and int(天数列) < len(cells):
            if not str(cells[int(天数列)]).strip():
                原 = 本条["天数"]
                if 原 is not None and (原 == 本条["人数"] or 原 == 本条["金额"]):
                    本条["天数"] = None
        if 本条["人数"] and 本条["天数"] and 本条["天数"] < 本条["人数"]:
            本条["人数"], 本条["天数"] = 本条["天数"], 本条["人数"]
        出.append(本条)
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
