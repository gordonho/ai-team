# -*- coding: utf-8 -*-
"""把样例 CSV 转成 Excel，验证 openpyxl 路径。"""
import csv, openpyxl
for f in ["样例1-正常", "样例2-缺字段"]:
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "差旅费报销单"
    with open(f"样例单/{f}.csv", encoding="utf-8") as fh:
        for row in csv.reader(fh):
            ws.append(row)
    wb.save(f"样例单/{f}.xlsx")
    print("生成", f"样例单/{f}.xlsx")
