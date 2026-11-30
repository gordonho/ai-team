# -*- coding: utf-8 -*-
"""参数表自检：参数残缺时，判定不成立，而不是「查不到就没有限制」。
这是 3 校复测后新增的一层——安徽师大那种「公开但残缺」的制度，
必须让引擎自己说出缺什么，而不是默默按默认值算。
"""
from decimal import Decimal
from typing import Optional


class 参数完整性:
    # 判定住宿限额必需
    住宿必需 = ["住宿限额", "地区分类", "职级映射"]
    # 判定伙食/交通必需
    定额必需 = ["伙食标准", "市内交通标准"]

    def __init__(self, 参):
        self.参 = 参
        self.缺 = []

    def 检查(self) -> list:
        """返回缺失项清单；空列表 = 完整。"""
        参 = self.参
        if not 参.住宿限额:
            self.缺.append(("住宿限额", "无法判定住宿费是否超限"))
        if not 参.地区分类:
            self.缺.append(("地区分类", "无法确定目的地的限额档"))
        if not 参.职级映射:
            self.缺.append(("职级映射", "无法确定报销人对应哪一档"))
        else:
            空档 = [k for k, v in 参.职级映射.items() if v is None]
            if 空档:
                self.缺.append(("职级映射（部分）", f"以下职称无对应档位：{'、'.join(空档)}"))
        if not 参.伙食标准 or 参.伙食标准 == 0:
            self.缺.append(("伙食标准", "无法判定伙食补助是否超额"))
        if not 参.市内交通标准 or 参.市内交通标准 == 0:
            self.缺.append(("市内交通标准", "无法判定市内交通是否超额"))
        return self.缺

    def 影响(self, 项: str) -> Optional[str]:
        """某项判定受哪个缺失参数影响；不受影响返回 None。"""
        映射 = {
            "住宿限额": ["住宿限额", "地区分类", "职级映射"],
            "住宿限额（部分）": ["职级映射（部分）"],
            "伙食补助": ["伙食标准"],
            "市内交通": ["市内交通标准"],
        }
        缺名 = {c[0] for c in self.缺}
        for k in 映射.get(项, []):
            if k in 缺名:
                return k
        return None


def 生成自检报告(参) -> str:
    """给用户看的自检报告。"""
    c = 参数完整性(参)
    缺 = c.检查()
    if not 缺:
        return "参数表完整，可支撑全部判定。"
    行 = ["参数表不完整，以下判定将无法成立（不是「无限制」，是「判不了」）："]
    for 名, 后果 in 缺:
        行.append(f"  · {名} — {后果}")
    return "\n".join(行)
