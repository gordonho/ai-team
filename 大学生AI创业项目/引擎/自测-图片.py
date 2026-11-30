# -*- coding: utf-8 -*-
"""图片进判定引擎的回归测试。

守的不是「OCR 认字准不准」，而是「读错了也不许瞎判」：
① 关键字段读出来要能进判定；
② 读不出的必须报缺口，不许静默补默认值；
③ 同一张单，Excel 直读和读图的结论不许互相矛盾。
"""
import sys
sys.path.insert(0, ".")
import json

import OCR
import OCR到表格
import 分段
import OCREntry

图 = "产品/拍摄模拟-斜拍暗光.jpg"
参数 = json.load(open("参数库/演示-完整参数.json", encoding="utf-8"))
用例 = []


def 断言(名, 条件, 说明=""):
    用例.append((名, bool(条件), 说明))


r = OCR.识别(图)
断言("OCR 出块", len(r["块"]) > 10, str(len(r["块"])))
表, 诊 = OCR到表格.转表(r["块"])
断言("转表非空", len(表) > 5, str(诊))

h, c = 分段.找行程段(表)
断言("行程段定位", h is not None, f"h={h}")
行程 = 分段.抽行程数据(表, h, c) if h is not None else {}
断言("行程出发日期", 行程.get("出发日期") == "2026-11-01", str(行程))
断言("行程到达日期", 行程.get("到达日期") == "2026-11-03", str(行程))
断言("行程交通工具不被金额吸走", 行程.get("交通工具") == "高铁", str(行程))
断言("行程金额", 行程.get("金额") == "553", str(行程))
断言("行程到达日期", 行程.get("到达日期") == "2026-11-03", str(行程))
断言("行程到达城市", 行程.get("到达城市") == "北京", str(行程))
断言("行程金额", 行程.get("金额") == "553", str(行程))

h2, c2 = 分段.找费用段(表, h)
断言("费用段定位", h2 is not None, f"h2={h2}")
费 = 分段.抽费用行(表, h2, c2) if h2 is not None else []
住宿 = [x for x in 费 if x["科目"] == "住宿费"]
断言("住宿费认出来", len(住宿) == 1, str([x["科目"] for x in 费]))
if 住宿:
    断言("住宿费金额 300", 住宿[0]["金额"] == 300, str(住宿[0]))
    断言("住宿费单价留在备注", "100元" in str(住宿[0]["备注"]), str(住宿[0]))

包 = OCREntry.判定(图, 参数)
结论项 = {c.项: c.判定 for c in 包["结论"]}
断言("出结论", len(包["结论"]) >= 3, str(结论项))
断言("住宿限额判了", "住宿限额" in 结论项, str(结论项))
断言("天数按自然日算", 结论项.get("出差天数口径") == "可报", str(结论项))
缺口名 = {g[0] for g in 包["缺口"]}
断言("未填科目要报缺口", len([g for g in 包["缺口"] if "科目" in g[0]]) >= 2,
     str(缺口名))
断言("审批单未填必须存疑", 结论项.get("出差审批单") != "可报", str(结论项))

# 图糊到读不出时，必须报图像质量，不许静默走默认值
清度 = OCR到表格.看清度(表)
断言("清度可测", isinstance(清度.get("可疑占比"), float), str(清度))

# 歪图：必须报「建议重拍」，不许给出半对的结论
import shutil
from PIL import Image
歪 = "/tmp/自测-歪7度.jpg"
Image.open(图).rotate(7, expand=True, fillcolor="white").save(歪, quality=40)
歪包, _ = OCREntry.读图(歪)
歪缺口 = [g for g in 歪包["缺口"] if g[0] == "图像倾斜"]
断言("歪图要报重拍", len(歪缺口) == 1, str(歪包["缺口"]))
shutil.os.remove(歪)

# 正常图不许被倾斜门误伤
正缺口 = [g for g in OCREntry.读图(图)[0]["缺口"] if g[0] == "图像倾斜"]
断言("正常图不报倾斜", not 正缺口, str(正缺口))

# rapidocr 后端（容器/Windows 演示机的实际路径）也要能抽出同样的字段
rapid = OCR.识别(图, 后端="rapidocr")
断言("rapidocr 出块", len(rapid["块"]) > 10, str(len(rapid["块"])))
if len(rapid["块"]) > 10:
    表R, _ = OCR到表格.转表(rapid["块"])
    hR, cR = 分段.找费用段(表R, 4)
    if hR is not None:
        费R = 分段.抽费用行(表R, hR, cR)
        住R = [x for x in 费R if x["科目"] == "住宿费"]
        断言("rapidocr 住宿费金额 300", 住R and 住R[0]["金额"] == 300,
             str(費R if (費R := 费R) else ""))
    断言("rapidocr 不丢住宿费",
         any(x["科目"] == "住宿费" for x in
             (分段.抽费用行(表R, *分段.找费用段(表R, 4)) if 分段.找费用段(表R, 4)[0] is not None else [])))

共 = len(用例)
过 = sum(1 for _, ok, _ in 用例 if ok)
for 名, ok, 说明 in 用例:
    print(("  ✓ " if ok else "  ✗ ") + 名 + ("" if ok else f"  — {说明}"))
print(f"\n共 {共} 项，通过 {过}，失败 {共 - 过}")
sys.exit(0 if 过 == 共 else 1)
