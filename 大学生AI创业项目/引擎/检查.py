# -*- coding: utf-8 -*-
"""命令行入口：python3 检查.py <报销单.csv|.xlsx> <参数表.json>"""
import json, sys
from decimal import Decimal
from parse import 读任何
from check import 校验, 参数表

def dec(d, k):
    """null 放行成 None，绝不默认成 0。0 会算出「应发 0 元」再判不可报。"""
    v = d.get(k)
    return None if v is None else Decimal(str(v))


def 载参数(路径):
    d = json.load(open(路径, encoding="utf-8"))
    # JSON 的 {"A|司局级": 700} 还原成元组键
    限额 = {}
    for k, v in d.get("住宿限额", {}).items():
        a, b = k.split("|")
        限额[(a, b)] = Decimal(str(v))
    return 参数表(
        住宿限额=限额,
        地区分类=d.get("地区分类", {}),
        伙食标准=dec(d, "伙食标准"),
        市内交通标准=dec(d, "市内交通标准"),
        报销时限天数=d.get("报销时限天数"),
        网约车口径=d.get("网约车口径"),
        职级映射=d.get("职级映射", {}),
    )

def 主(argv):
    if len(argv) < 3:
        print(__doc__); return 2
    单, 告警 = 读任何(argv[1])
    if 单 is None:
        print("读取失败：", "；".join(告警)); return 1
    参 = 载参数(argv[2])

    print(f"报销人职级：{单.报销人职级}　目的地：{单.目的地省份}/{单.目的地城市}"
          f"　{单.出发日} 至 {单.返程日}　票据 {len(单.票据)} 张")
    if 告警:
        print("\n解析告警：")
        for w in 告警: print("  ⚠", w)

    print("\n判定结果：")
    统计 = {}
    for r in 校验(单, 参):
        统计[r.判定] = 统计.get(r.判定, 0) + 1
        print(f"  [{r.判定}] {r.项} — {r.依据}" + (f" — {r.说明}" if r.说明 else ""))
    print("\n汇总：" + "　".join(f"{k} {v}" for k, v in 统计.items()))
    # 退出码：有「不可报」返回 1，方便以后接 CI
    return 1 if 统计.get("不可报") else 0

if __name__ == "__main__":
    sys.exit(主(sys.argv))
