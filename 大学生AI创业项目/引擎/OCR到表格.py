# -*- coding: utf-8 -*-
"""OCR 结果 → 二维表 → 交给 分段 解析。

核心问题：OCR 给的是「带坐标的零散文本块」，表格解析要的是「行列对齐的二维数组」。
中间这一步做两件事：
① 按 y 归行（同行的块合并）
② 按 x 归列（列的位置从表头行学出来，不能硬编码）

诚实边界：OCR 读错的字，下游一律当作「读到了别的字」处理，不会自己纠正。
凡是对不上锚点的，都会进缺口——这是设计，不是缺陷。
"""
import re


def _整数化(块们, 轴="x"):
    return sorted({round(t[1] if 轴 == "x" else t[2]) for t in 块们})


def 归行(块们, 容差=14):
    """文本块按 y 归成行。

    容差要跟坐标系同量纲（Vision 坐标我乘了 10000，行距 300–600），
    所以用 估容差() 自适应，别硬编码。
    """
    if not 块们:
        return []
    排 = sorted(块们, key=lambda t: t[2])
    行 = []
    for 文本, x, y in 排:
        if 行 and abs(y - 行[-1]["y"]) <= 容差:
            行[-1]["块"].append((x, 文本))
            行[-1]["y"] = (行[-1]["y"] * (len(行[-1]["块"]) - 1) + y) / len(行[-1]["块"])
        else:
            行.append({"y": y, "块": [(x, 文本)]})
    for r in 行:
        r["块"].sort()
    return 行


def 学列位(行们, 已知表头=None):
    """从表头行学列起点。没有表头就按最密集的 x 分布聚类。

    真实报销单表头一般是 4–8 列，所以最多取 12 个列位。
    """
    if 已知表头 is not None:
        起 = [x for x, _ in 已知表头]
    else:
        xs = []
        for r in 行们:
            xs.extend(x for x, _ in r["块"])
        if not xs:
            return []
        xs.sort()
        组 = [[xs[0]]]
        for x in xs[1:]:
            if x - 组[-1][-1] <= 60:
                组[-1].append(x)
            else:
                组.append([x])
        起 = [sum(g) / len(g) for g in 组]
    起.sort()
    return 起[:12]


def 拆格(表):
    """把「一格挤了多个表头词」拆回多格：OCR 把同一行的表头读成一串。

    最后一格如果是备注正文（长句），保留不拆——那是备注不是表头。
    """
    表头词 = ("出发日期", "出发城市", "到达日期", "到达城市", "交通工具", "金额",
              "其他费用项", "费用项目", "人数", "天数", "备注说明")
    出 = []
    for r in 表:
        行 = []
        for c in r:
            c = c.strip()
            if not c:
                行.append("")
                continue
            命中 = [w for w in 表头词 if w in c]
            if len(命中) >= 2 and len(c) <= 40:
                余 = c
                for w in 命中:
                    余 = 余.replace(w, "", 1)
                if len(余.strip()) <= 4:      # 拆完只剩标点/空白，说明整格都是表头
                    行.extend(命中)
                    continue
            行.append(c)
        出.append(行)
    # 列数对齐到最大值
    宽 = max((len(r) for r in 出), default=0)
    return [r + [""] * (宽 - len(r)) for r in 出]


def 续行(表, 锚词=("出发日期", "出发城市", "费用项", "人数", "住宿费", "伙食补助",
                   "交通补助", "市内交通费", "总计")):
    """OCR 的致命特性：同一物理行的表头和数据可能落在上下相邻两行。

    Vision 对每个文本块单独给 y，同一行文字的 y 能差 200+（图片被旋转 1.2 度时更明显）。
    结果就是「出发日期 出发城市」在第 6 行，「2026-11-01 南京」在第 9 行，
    中间还夹着别的。这里按「锚词所在行之后、最近的有值行」重新对齐。

    只做纵向补位，不改内容——补错会进缺口，不会静默出错。
    """
    出 = [list(r) for r in 表]
    用掉 = set()
    for i, r in enumerate(表):
        if not any(w in c for c in r if c.strip() for w in 锚词):
            continue
        是表头 = sum(1 for c in r if c.strip()) >= 2   # 表头行多格有词，不许塞数据
        if 是表头:
            continue
        if any(c.strip() for c in r):
            # 该行已有内容，只补齐右侧缺的格
            空位 = [j for j, c in enumerate(r) if not c.strip()]
            for k in range(i + 1, min(i + 3, len(表))):
                if k in 用掉:
                    continue
                供 = [(j, c) for j, c in enumerate(表[k]) if c.strip()]
                if not 供:
                    continue
                # 只搬「整行都是数字/日期」的行。混着文字的是备注或说明，
                # 搬过来会把备注塞进金额格。
                纯数值 = all(
                    (sum(ch.isdigit() for ch in c) / max(len(c), 1)) >= 0.5
                    and "元" not in c and not c.endswith("人 天")
                    for _, c in 供)
                if 纯数值:
                    for j, c in 供:
                        if j in 空位:
                            出[i][j] = c
                            空位.remove(j)
                    用掉.add(k)
                    break
    return 出


def 归列(行们, 列位):
    """每行按列位切分。离某列位最近的块归到该列；超过半列宽的不归。

    这一步是对齐的唯一依据——OCR 坐标错位会直接表现为「落错列」，
    所以解析层必须锚定、不能按位置猜语义。
    """
    if not 列位:
        return []
    半宽 = []
    for i, x in enumerate(列位):
        左 = (x + 列位[i - 1]) / 2 if i > 0 else x - 400
        右 = (x + 列位[i + 1]) / 2 if i < len(列位) - 1 else x + 400
        半宽.append((左, 右))
    # 标签格与值格常在不同列，但把「标签右侧同一物理行」的值合并到标签格里，
    # 才能让下游 抽竖向键值 认得出来。这是排版事实，不是语义猜测：
    # 标签在左、值在右是中日韩表单的通用约定。
    出 = []
    for r in 行们:
        行 = [""] * len(列位)
        for x, 文本 in r["块"]:
            命 = None
            for i, (左, 右) in enumerate(半宽):
                if 左 <= x < 右:
                    命 = i
                    break
            if 命 is None:
                continue
            行[命] = (行[命] + " " + 文本).strip() if 行[命] else 文本
        # 同一行里有标签列 + 值列：值挂到标签后面，形如「出差人职称 副教授」
        非空 = [i for i, c in enumerate(行) if c.strip()]
        # 只合并「标签格 + 紧随其后的一个纯中文短值格」（键值区）。
        # 数据行首格是科目名、后面跟数字，不能合并——合并了就丢了金额所在列。
        if len(非空) >= 2:
            首, 次 = 非空[0], 非空[1]
            a, b = 行[首].strip(), 行[次].strip()
            是标签 = (len(a.split()) == 1 and len(a) <= 8)
            是短中文值 = (len(b.split()) == 1 and 1 <= len(b) <= 12
                         and not any(ch.isdigit() for ch in b))
            if 是标签 and 是短中文值:
                行[首] = a + " " + b
                行[次] = ""
        出.append(行)
    return 出


def 估容差(块们):
    """行距自适应。两种后端 y 尺度差三十倍（Vision 归一化×10000、rapidocr 像素）。

    直接对 y 间隔排序会被「同一行里几个块 y 几乎一样」污染，测得偏小、把行压扁。
    改用「整张图的行数」定容差：先按 8 分位粗分一次，数出分成几行，
    再用图高 ÷ 行数 × 0.45 反推。这个量级对两种坐标系都成立。
    """
    if len(块们) < 3:
        return 14
    ys = sorted(b[2] for b in 块们)
    高 = ys[-1] - ys[0]
    间 = sorted(d for d in (ys[i + 1] - ys[i] for i in range(len(ys) - 1)) if d > 0)
    if not 间 or 高 <= 0:
        return 14
    粗 = 间[len(间) // 12]  # 粗略的「同一行抖动」量级
    行数 = 1
    for k in range(len(ys) - 1):
        if ys[k + 1] - ys[k] > 粗:
            行数 += 1
    if 行数 < 2:
        return max(粗, 0.5)
    return max(高 / 行数 * 0.45, 0.5)


def 抬行(表):
    """OCR 把同一物理行拆成上下两行时，把下面那行并回去。

    判据只有一个：下行全是「值」——纯数字、日期、城市/工具这类短词，
    没有任何表头词、没有科目名。这样的行一定是上面那行的续行。
    Excel 直读不会出现，行为不变；OCR 抖动大时才起作用。
    """
    表头词 = ("出发日期", "出发城市", "到达日期", "到达城市", "交通工具",
              "其他费用项", "费用项目", "人数", "天数", "备注说明", "金额", "总计")
    科目 = ("住宿费", "伙食补助", "交通补助", "市内交通费", "交通费", "旅馆费",
            "会议费", "其它费用", "其他费用")
    import re as _re

    def 是值(c):
        c = c.strip()
        if not c:
            return True
        if _re.fullmatch(r"[\d.,:/-]+", c):
            return True                      # 数字、日期、金额
        if _re.search(r"\d{4}", c):
            return True                      # 含年份的词一定不是表头
        if any(w in c for w in 表头词 + 科目):
            return False
        return len(c) <= 6                   # 「南京」「高铁」这类短词

    出 = []
    for r in 表:
        非空 = [c.strip() for c in r if c.strip()]
        if 非空 and all(是值(c) for c in 非空) and 出:
            上 = 出[-1]
            # 表头行绝不接收值：并进表头会把「出发日期」那行污染成数据行
            上行是表头 = sum(1 for c in 上 if c.strip() and any(w in c for w in 表头词)) >= 2
            if any(c.strip() for c in 上) and not 上行是表头:
                搬了 = False
                for j, c in enumerate(r):
                    if not c.strip():
                        continue
                    # 只填上面空着的格，绝不覆盖、绝不丢字
                    if j < len(上) and not 上[j].strip():
                        上[j] = c.strip()
                        搬了 = True
                if 搬了:
                    continue
        出.append(list(r))
    return 出


def 合费行(表, 科目=("住宿费", "伙食补助", "交通补助", "市内交通费", "交通费",
                     "旅馆费", "其 他", "其他费用")):
    """费用段 OCR 会把「科目名」和「数字」拆成两行，且顺序不固定。

    这里把科目行与紧邻的数字行合成一行，数字按原列位保留
    （不往前挤，否则列位跟表头对不上）。
    """
    出 = []
    待并 = None        # 上一行是科目行时，指向它在 出 里的下标
    for r in 表:
        cs = [c.strip() for c in r if c.strip()]
        是科目行 = any(c in 科目 or c.startswith("总计") for c in cs)
        是数字行 = bool(cs) and not 是科目行 and all(
            (sum(ch.isdigit() for ch in c) / max(len(c), 1) >= 0.5) or "元/人" in c
            for c in cs) and any(ch.isdigit() for ch in "".join(cs))
        # 数字行只并给「科目行」，绝不并给表头行：表头下面那行数字是表头自己的
        # 示例（「人数 1 天数 2」），并进科目行会把住宿费人数写成 1，把真值 3 挤掉。
        if 是数字行 and 待并 is not None:
            上 = 出[待并]
            上行是表头 = sum(1 for c in 上 if c.strip() and any(
                w in c for w in ("其他费用项", "费用项目", "备注说明", "人数", "天数", "金额"))) >= 2
            if not 上行是表头:
                for j, c in enumerate(r):
                    if c.strip() and j < len(上) and not 上[j].strip():
                        上[j] = c.strip()
                待并 = None
                continue
            # 落到表头行下面的数字，说明表头行有残留，把它并回表头行以外的那一行
        出.append([c.strip() for c in r])
        待并 = len(出) - 1 if 是科目行 else None
        # 备注行（纯文字、无数字）若紧跟科目行且该行备注列为空，收进备注
        if cs and not 是科目行 and 待并 is not None:
            if not any(ch.isdigit() for ch in "".join(cs)) and len(cs) == 1:
                关 = 出[待并]
                if len(关) > 6 and not 关[6]:
                    关[6] = cs[0]
                    出.pop()
                    待并 = len(出) - 1
    # 重排成等宽
    宽 = max((len(r) for r in 出), default=0)
    return [r + [""] * (宽 - len(r)) for r in 出]


def 补全表头(表):
    """OCR 读不出中缝文字时，表头会散成几行（「出发日期 出发城市」在上，
    「到达日期 到达城市」「交通工具 金额」在下）。这里把相邻的三行表头
    合成一行，让 找行程段 能一次命中。

    只在「这几行里没有任何纯数据行」时才合并，避免把数据行吃进表头。
    """
    表头词 = ("出发日期", "出发城市", "到达日期", "到达城市", "交通工具", "金额",
              "其他费用项", "人数", "天数", "备注说明")
    def 是表头行(r):
        cs = [c for c in r if c.strip()]
        return cs and all(any(w in c for w in 表头词) for c in cs)

    出, i = [], 0
    while i < len(表):
        if 是表头行(表[i]):
            j = i
            while j + 1 < len(表) and 是表头行(表[j + 1]):
                j += 1
            if j > i:
                宽 = max(len(r) for r in 表[i:j + 1])
                合 = [""] * 宽
                for r in 表[i:j + 1]:
                    for k, c in enumerate(r):
                        if c.strip() and not 合[k]:
                            合[k] = c.strip()
                出.append(合)
                i = j + 1
                continue
        出.append(表[i])
        i += 1
    return 出


def 区段内(表):
    """表头列位按区段学：行程段和费用段的「金额」在不同列。

    做法：遇到表头行就切换当前列位，返回 (行, 该行所属列位字典)。
    """
    键们 = ("出发日期", "出发城市", "到达日期", "到达城市", "交通工具",
            "其他费用项", "人数", "天数", "备注说明", "金额")
    当前 = {}
    出 = []
    for r in 表:
        新 = {}
        for j, c in enumerate(r):
            c = str(c).strip()
            if c in 键们:
                新[c] = j
        if len(新) >= 2:
            当前 = 新
        出.append(([str(x).strip() for x in r], dict(当前)))
    return 出


def 补数位(表, 中心=("人数", "天数")):
    """数字格跟表头错位时重新落位（OCR 不保证列对齐）。

    规则（全部由实测逼出来）：
    ① 列位按区段学：行程段和费用段的「金额」不在同一列。
    ② 日期只落日期列，钱只落金额列，其余数字就近填空列。
    ③ 表头行不参与。
    ④ 落位时被挤出来的文字不许丢，挪去备注列。
    """
    出 = [list(r) for r in 表]
    区段 = 区段内(表)

    def 是表头行(r):
        # 表头行 = 至少 3 格是纯表头词。数据行「住宿费 3 100元/人天 300」
        # 也会撞上「格数>=3 + 含关键词」，所以只认完整词。
        词 = {"出发日期", "出发城市", "到达日期", "到达城市", "交通工具",
              "其他费用项", "费用项目", "人数", "天数", "备注说明", "金额"}
        cs = [c.strip() for c in r if c.strip()]
        return sum(1 for c in cs if c in 词) >= 3

    # 表头行列位要在该行自身被清空之前就读出来（表头词本身就是线索，
    # 靠 区段内 的累积结果有时会漏掉刚出现的列）
    当前 = {}
    for i, r in enumerate(出):
        新 = {}
        for j, c in enumerate(r):
            if c.strip() in ("出发日期", "出发城市", "到达日期", "到达城市", "交通工具",
                            "其他费用项", "费用项目", "人数", "天数", "备注说明", "金额"):
                新[c.strip()] = j
        if len(新) >= 2:
            当前 = 新
        elif i < len(区段) and 区段[i][1]:
            当前 = 区段[i][1]
        if 是表头行(r) or not 当前:
            continue
        词位 = 当前
        注列 = 词位.get("备注说明")
        金列 = 词位.get("金额")

        def 挪到备注(原, 自己):
            if not 原:
                return True
            if 注列 is not None and 注列 < len(r):
                if not r[注列].strip():
                    r[注列] = 原
                    return True
                if r[注列].strip() in ("备注说明",):
                    r[注列] = 原        # 表头残留不算占用
                    return True
                return False
            # 没有备注列：插一格，不丢字
            r.insert(len(r) - 1, 原)
            return True

        for j, c in enumerate(r):
            c = c.strip()
            if not c or not any(ch.isdigit() for ch in c):
                continue
            # 日期
            if re.search(r"\d{4}\s*[-/年]\s*\d{1,2}", c):
                if j in (词位.get("出发日期"), 词位.get("到达日期")):
                    continue
                候 = sorted((abs(j - k), k) for 键 in ("出发日期", "到达日期")
                           if (k := 词位.get(键)) is not None and not r[k].strip()
                           and abs(j - k) <= 3)
                if 候:
                    r[候[0][1]] = c
                    r[j] = ""
                continue
            # 金额：把「像金额的数字」放进金额列。
            # 金额列原来的东西（表头词、单价文字、错位备注）一律挪去备注列，
            # 挪不开就不动——宁可少挪一格，也不丢字。
            是钱 = len(c) >= 3 and not any(w in c for w in ("元", "/", "人", "天", "：", ":"))
            金列原 = r[金列].strip() if 金列 is not None else ""
            if (金列 is not None and j != 金列 and abs(j - 金列) <= 4
                    and (是钱 or (c.isdigit() and j > 金列
                                 and (not 金列原 or 金列原 in ("金额", "总计"))))):
                if 金列原 and 金列原 not in ("金额", "总计"):
                    r[金列] = ""
                    if not 挪到备注(金列原, j):
                        r[金列] = 金列原
                        continue
                else:
                    r[金列] = ""
                r[金列] = c
                r[j] = ""
                continue
            if j in 词位.values():
                continue
            候 = sorted((abs(j - k), k) for k in 词位.values()
                       if not r[k].strip() and abs(j - k) <= 2)
            if 候 and len(c) >= 2:
                r[候[0][1]] = c
                r[j] = ""
    return 出


def 转表(块们):
    """OCR 块 → (二维表, 诊断)。

    OCR 与扫描件的现实是：文字块跟表格线不保证对齐，科目和金额经常被拆到
    上下两行。所以这里有一串修正步骤，每一步都只补「位置」，不猜「语义」：
    归行 → 归列 → 拆格 → 行程补位 → 表头合并 → 费用行合并 → 数字落位。
    任何一步纠正不了的东西都原样留下，交给下游报缺口。诊断必须能打印出来。
    """
    行们 = 归行(块们, 估容差(块们))
    列位 = 学列位(行们)
    表 = 归列(行们, 列位)
    表 = 拆格(表)
    表 = 续行(表)
    表 = 补全表头(表)
    表 = 抬行(表)
    表 = 合费行(表)
    表 = 补数位(表)
    诊断 = {
        "行数": len(行们),
        "列位数": len(列位),
        "容差": round(估容差(块们), 1),
        "非空行": sum(1 for r in 表 if any(c.strip() for c in r)),
    }
    return 表, 诊断


def 看清度(表):
    """粗判这张图读得够不够。不够就让上层说「图糊，重拍」，不要硬解。"""
    文字 = "".join(c for r in 表 for c in r)
    汉 = len(re.findall(r"[\u4e00-\u9fff]", 文字))
    乱 = len(re.findall(r"[^\u4e00-\u9fff\u0020-\u007e，。、：；（）《》%·￥-]", 文字))
    总 = max(len(文字), 1)
    return {"汉字数": 汉, "可疑字符": 乱, "可疑占比": round(乱 / 总, 3)}


if __name__ == "__main__":
    import sys, json
    import OCR
    r = OCR.识别(sys.argv[1])
    表, 诊断 = 转表(r["块"])
    print("后端", r["后端"], "诊断", 诊断, "清度", 看清度(表))
    for i, row in enumerate(表):
        print(f"{i:3d}", " | ".join(row))
