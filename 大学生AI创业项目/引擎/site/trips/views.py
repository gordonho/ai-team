# -*- coding: utf-8 -*-
import json

from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from .services import 体检, 读上传

类映射 = {"可报": "t-ok", "不可报": "t-no", "存疑": "t-q", "未明示": "t-u"}

示例参数 = json.dumps({
    "住宿限额": {"A|司局级": 700, "A|其他": 500},
    "地区分类": {"北京": "A"},
    "伙食标准": 100, "市内交通标准": 80,
    "报销时限天数": 90, "网约车口径": "silent",
    "职级映射": {"正教授": "司局级", "副教授": None},
}, ensure_ascii=False, indent=2)


def healthz(request):
    return JsonResponse({"status": "ok"})


@require_http_methods(["GET", "POST"])
def index(request):
    ctx = {"参数": 示例参数, "结果": None, "错误": None, "头部": "", "警告": [], "参缺": [], "汇总": {}}

    if request.method == "GET":
        return render(request, "trips/index.html", ctx)

    参数文本 = request.POST.get("参数", "")
    ctx["参数"] = 参数文本
    f = request.FILES.get("单子")

    if not f:
        ctx["错误"] = "没上传报销单"
        return render(request, "trips/index.html", ctx)

    try:
        d = json.loads(参数文本)
        if not isinstance(d, dict):
            raise ValueError("顶层必须是 JSON 对象")
    except Exception as e:
        ctx["错误"] = f"参数表 JSON 解析失败：{e}"
        return render(request, "trips/index.html", ctx)

    try:
        单, 告警 = 读上传(f)
    except Exception as e:
        ctx["错误"] = f"读取失败：{e}"
        return render(request, "trips/index.html", ctx)

    if 单 is None:
        ctx["错误"] = "读取失败：" + "；".join(告警)
        return render(request, "trips/index.html", ctx)

    try:
        结论们, 参缺 = 体检(d, 单)
    except Exception as e:
        ctx["错误"] = f"参数表字段不合法：{e}"
        return render(request, "trips/index.html", ctx)

    结果 = [{"item": r.项, "verdict": r.判定, "basis": r.依据,
             "note": r.说明, "cls": 类映射.get(r.判定, "")} for r in 结论们]
    汇总 = {}
    for r in 结果:
        汇总[r["verdict"]] = 汇总.get(r["verdict"], 0) + 1

    ctx.update({
        "结果": 结果,
        "汇总": 汇总,
        "警告": 告警,
        "参缺": 参缺,
        "头部": (f"{单.报销人职级}　{单.目的地省份}/{单.目的地城市}　"
                 f"{单.出发日} 至 {单.返程日}　票据 {len(单.票据)} 张"),
    })
    return render(request, "trips/index.html", ctx)
