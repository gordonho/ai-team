# -*- coding: utf-8 -*-
"""判定引擎 v0：结构校验，不做金额猜测。
铁律：代码里不许出现任何学校名；每结论带条款；判不了标存疑。
"""
from dataclasses import dataclass, field
from typing import Optional
from decimal import Decimal

# 第四档：未明示 = 制度确实没写（区别于「存疑＝证据不足」）
可报, 不可报, 存疑, 未明示 = "可报", "不可报", "存疑", "未明示"


@dataclass
class 票据:
    类型: str            # 城市间交通费/住宿费/伙食补助/市内交通
    金额: Optional[Decimal] = None
    天数: Optional[int] = None
    人数: Optional[int] = None
    单价: Optional[Decimal] = None
    有发票: Optional[bool] = None   # None = 单据未填
    公务卡: Optional[bool] = None
    交通工具等级: Optional[str] = None   # 火车/轮船/飞机/其他
    座位等级: Optional[str] = None        # 一等座/二等座/经济舱/公务舱...


@dataclass
class 报销单:
    单位: str
    报销人职级: str          # 由参数表映射，引擎不猜
    目的地省份: str
    目的地城市: str
    出发日: str              # YYYY-MM-DD
    返程日: str
    有审批单: Optional[bool] = True   # None = 单据未填，不等于没有
    会议主办方安排食宿: bool = False
    其他单位负担交通住宿: bool = False
    票据: list = field(default_factory=list)


@dataclass
class 参数表:
    住宿限额: dict          # {(地区类别, 职级档): Decimal}
    地区分类: dict          # {省份: 地区类别}
    伙食标准: Decimal
    市内交通标准: Decimal
    报销时限天数: Optional[int] = None
    网约车口径: Optional[str] = None   # exclude/silent/lease_allowed
    职级映射: dict = field(default_factory=dict)  # 报销人职级 -> 档位；空则存疑


@dataclass
class 结论:
    项: str
    判定: str
    依据: str
    说明: str = ""


def 自然日(出发日: str, 返程日: str) -> int:
    from datetime import date
    a = date.fromisoformat(出发日); b = date.fromisoformat(返程日)
    return (b - a).days + 1


def 参数缺失(参: 参数表, 单: 报销单) -> list:
    """缺标准不能算成 0，也不能算成不限制。返回 [(缺失项名, 后果说明)]。
    只报本单真正要用的项：单子上没有伙食票，就不必为伙食标准缺失报警。"""
    缺 = []
    if 参.伙食标准 is None:
        if any(t.类型 == "伙食补助" for t in 单.票据):
            缺.append(("伙食标准", "参数表未载伙食补助标准，无法判定是否超额"))
    if 参.市内交通标准 is None:
        if any(t.类型 == "市内交通" for t in 单.票据):
            缺.append(("市内交通标准", "参数表未载市内交通标准，无法判定是否超额"))
    if not 参.住宿限额:
        缺.append(("住宿限额", "参数表无住宿限额表"))
    if not 参.地区分类:
        缺.append(("地区分类", "参数表无地区分类，无法定位限额档"))
    return 缺


def 校验(单: 报销单, 参: 参数表) -> list:
    结果 = []
    def 记(项, 判定, 依据, 说明=""):
        结果.append(结论(项, 判定, 依据, 说明))

    # A1 出差审批单（未填不是「没有」，必须区分）
    if 单.有审批单 is False:
        记("出差审批单", 不可报, "第四条", "明确无审批单，不得报销")
    elif 单.有审批单 is None:
        记("出差审批单", 存疑, "第四条", "单据未填审批单状态，需人工确认")
    else:
        记("出差审批单", 可报, "第四条")

    # B1 无住宿发票 → 一票否决（第二十五条）
    住 = next((t for t in 单.票据 if t.类型 == "住宿费"), None)
    if 住 and 住.有发票 is False:
        for 项 in ["住宿费", "城市间交通费", "伙食补助", "市内交通"]:
            记(项, 不可报, "第二十五条", "实际住宿无发票，住宿费及其余三费一并不得报销")
        return 结果   # 一票否决，后面的都不必算

    # A3 住宿发票要素
    if 住:
        if 住.天数 is None or 住.人数 is None or 住.单价 is None:
            记("住宿发票要素", 存疑, "第十四条", "缺天数/人数/单价，需索要住宿清单")
        else:
            记("住宿发票要素", 可报, "第十四条")

    # B2 交通工具等级（只判「是否超档」，档位表由参数给）
    for t in 单.票据:
        if t.类型 == "城市间交通费" and t.座位等级:
            记("交通工具等级", 存疑, "第七条", f"座位等级「{t.座位等级}」需与本校等级表比对，参数表未含等级表")

    # B5 网约车/出租车：省级口径三种（明确排除 / 未明示 / 经批准租赁）
    for t in 单.票据:
        if t.类型 in ("网约车", "出租车"):
            口径 = 参.网约车口径     # exclude / silent / lease_allowed / None
            if 口径 == "exclude":
                记(t.类型, 不可报, "第七条", "本省交通工具等级表明确排除出租小汽车与网约车")
            elif 口径 == "lease_allowed":
                记(t.类型, 存疑, "补充通知", "经单位批准租用社会车辆的，费用列差旅费；需查批准手续")
            elif 口径 == "silent":
                记(t.类型, 未明示, "第七条", "制度只排除「出租小汽车」，未提网约车；按出租车处理或走租赁通道，均需人工确认")
            else:
                记(t.类型, 未明示, "第七条", "参数表未载本省网约车口径")

    # B3 会议主办方安排食宿
    if 单.会议主办方安排食宿:
        for 项 in ["伙食补助", "市内交通"]:
            记(项, 不可报, "第三十条", "主办方已统一安排食宿，不得重复报销")

    # B4 其他单位负担
    if 单.其他单位负担交通住宿:
        for 项 in ["伙食补助", "市内交通"]:
            记(项, 不可报, "校级细则", "其他单位负担交通住宿，不发放伙食与市内交通")

    # 占位：结构性否决已记录的项，后续金额判定不再重复输出
    已否决 = {r.项 for r in 结果 if r.判定 == 不可报}

    # C1 天数口径
    天 = 自然日(单.出发日, 单.返程日)
    记("出差天数口径", 可报, "第十六条", f"按自然日历天数 = {天} 天")

    # C0 参数缺失闸门：缺标准 ≠ 无限制。缺了就直接判不了，不进金额计算。
    缺 = 参数缺失(参, 单)
    缺项 = {n for n, _ in 缺}

    # C4 职级映射
    档 = 参.职级映射.get(单.报销人职级)
    if 档 is None:
        记("职级档位", 存疑, "第十三条", f"「{单.报销人职级}」对应档位未在参数表中定义，需问财务办")
        return 结果   # 档位不确定，金额判定全部无意义

    # C0' 参数缺失输出：放在档位确定之后，避免两处同时缺时只报一处
    for 名, 后果 in 缺:
        记(名, 存疑, "参数缺失", f"{后果}——判定不成立（非「无限制」）")

    # D1 住宿限额
    if 住 and 住.单价:
        类别 = 参.地区分类.get(单.目的地省份)
        if 类别 is None:
            记("住宿限额", 存疑, "第十二条", f"目的地「{单.目的地省份}」不在参数表地区分类中")
        else:
            限额 = 参.住宿限额.get((类别, 档))
            if 限额 is None:
                记("住宿限额", 存疑, "第十二条", "参数表缺该地区类别的限额")
            elif 住.单价 > 限额:
                记("住宿限额", 不可报, "第十二条", f"单价 {住.单价} 超限 {限额}")
            else:
                记("住宿限额", 可报, "第十二条", f"单价 {住.单价} ≤ 限 {限额}")

    # D2 伙食补助
    伙 = next((t for t in 单.票据 if t.类型 == "伙食补助"), None)
    if 伙 and 伙.金额 is not None and "伙食补助" not in 已否决 and "伙食标准" not in 缺项:
        应发 = 参.伙食标准 * 天 * (伙.人数 or 1)
        if 伙.金额 > 应发:
            记("伙食补助", 不可报, "第十七条", f"{伙.金额} 超应发 {应发}")
        else:
            记("伙食补助", 可报, "第十七条", f"{伙.金额} ≤ {应发}")

    # D3 市内交通（中央定额 80，无需省表）
    交 = next((t for t in 单.票据 if t.类型 == "市内交通"), None)
    if 交 and 交.金额 is not None and "市内交通" not in 已否决 and "市内交通标准" not in 缺项:
        应发 = 参.市内交通标准 * 天 * (交.人数 or 1)
        if 交.金额 > 应发:
            记("市内交通", 不可报, "第二十条", f"{交.金额} 超应发 {应发}")
        else:
            记("市内交通", 可报, "第二十条", f"{交.金额} ≤ {应发}")

    # 报销时限
    if 参.报销时限天数:
        记("报销时限", 存疑, "校细则", f"需比对比报销日与返程日，参数时限 {参.报销时限天数} 天")

    return 结果


if __name__ == "__main__":
    import sys
    print("用法：python3 自测.py")
