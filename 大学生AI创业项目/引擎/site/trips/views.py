# -*- coding: utf-8 -*-
import json

from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods

from . import services
from .services import (体检, 读上传, 体检真实, 体检图片, 列参数库, 取参数, 图片后缀,
                       导出xlsx, 留存)

类映射 = {"可报": "t-ok", "不可报": "t-no", "存疑": "t-q", "未明示": "t-u"}

示例参数 = json.dumps({
    "住宿限额": {"A|司局级": 700, "A|其他": 500},
    "地区分类": {"北京": "A"},
    "伙食标准": 100, "市内交通标准": 80,
    "报销时限天数": 90, "网约车口径": "silent",
    "职级映射": {"正教授": "司局级", "副教授": "其他人员"},
}, ensure_ascii=False, indent=2)


def healthz(request):
    return JsonResponse({"status": "ok"})


@require_http_methods(["GET", "POST"])
def _记归属(request, 留存路径: str, 文件名: str, 结果: list, 参缺, 模式: str):
    """留存成功后登记「这一批属于谁」。失败不影响体检结果，但不许静默。

    留存路径形如 <根>/YYYY-MM-DD/HHMMSS-原名/，取最后两段当日与批。
    """
    from pathlib import Path as _P

    from .models import 单据记录

    try:
        段 = _P(留存路径).parts
        日, 批 = 段[-2], 段[-1]
    except Exception:
        return
    计数 = {}
    for r in 结果:
        计数[r["verdict"]] = 计数.get(r["verdict"], 0) + 1
    单据记录.objects.update_or_create(
        归属=request.user, 日=日, 批=批,
        defaults={"文件名": 文件名, "模式": 模式,
                  "可报": 计数.get("可报", 0), "存疑": 计数.get("存疑", 0),
                  "不可报": 计数.get("不可报", 0), "缺口": len(参缺 or [])},
    )


@login_required(login_url="/登录")
def index(request):
    ctx = {"参数": 示例参数, "结果": None, "错误": None, "头部": "", "警告": [], "参缺": [],
           "汇总": {}, "模式": "真实单", "表名": "", "代号": "", "参数库": 列参数库(),
           "选参": ""}

    if request.method == "GET":
        return render(request, "trips/index.html", ctx)

    # 选参数库优先于手贴 JSON：真实单据的档位口径各校不同，不能靠现场手写
    选参 = (request.POST.get("选参") or "").strip()
    ctx["选参"] = 选参
    参数文本 = request.POST.get("参数", "")
    if 选参:
        try:
            参数文本 = json.dumps(取参数(选参), ensure_ascii=False, indent=2)
        except Exception as e:
            ctx["错误"] = str(e)
            return render(request, "trips/index.html", ctx)
        ctx["参数"] = 参数文本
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

    模式 = request.POST.get("模式", "真实单")

    后缀 = ("." + f.name.rsplit(".", 1)[-1].lower()) if "." in f.name else ""

    if 后缀 in 图片后缀:
        try:
            包, 读错 = 体检图片(f, d)
        except Exception as e:
            ctx["错误"] = f"读图失败：{e}"
            return render(request, "trips/index.html", ctx)
        if 包 is None:
            ctx["错误"] = "读图失败：" + "；".join(读错)
            return render(request, "trips/index.html", ctx)
        结论们 = 包["结论"]
        参缺 = 包["缺口"]
        告警 = []
        单 = 包.get("单")
        ctx["表名"] = f.name
        ctx["代号"] = (包.get("结果") or {}).get("代号") or "图片"
        ctx["模式"] = "图片"
    elif 模式 == "真实单":
        表名 = (request.POST.get("表名") or "").strip() or None
        try:
            包, 读错 = 体检真实(f, d, 表名)
        except Exception as e:
            ctx["错误"] = f"读取失败：{e}"
            return render(request, "trips/index.html", ctx)
        if 包 is None:
            ctx["错误"] = "读取失败：" + "；".join(读错)
            return render(request, "trips/index.html", ctx)
        结论们 = 包["结论"]
        参缺 = 包["缺口"]
        告警 = []
        单 = 包.get("单")
        ctx["表名"] = 包.get("结果", {}).get("表名") or 表名 or ""
        ctx["代号"] = 包.get("结果", {}).get("代号") or ""
        ctx["模式"] = 模式
    else:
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

    # 判据 3：体检完成即留存原件与报告。留存失败要让人看见，不许吞掉。
    留存路径 = ""
    try:
        留存路径 = 留存(f, 包, 单)
        _记归属(request, 留存路径, f.name, 结果, 参缺, 模式)
    except Exception as e:
        告警.append(f"单据留存失败（原件未保存）：{e}")

    ctx.update({
        "结果": 结果,
        "汇总": 汇总,
        "留存路径": 留存路径,
        "警告": 告警,
        "参缺": 参缺,
        "头部": ((f"{单.报销人职级}　{单.目的地省份}/{单.目的地城市}　"
                  f"{单.出发日} 至 {单.返程日}　票据 {len(单.票据)} 张") if 单 else "单据未填，无票据可判"),
    })
    return render(request, "trips/index.html", ctx)


@require_http_methods(["GET"])
@login_required(login_url="/登录")
def 历史(request):
    """判据 3 的「可查」：上传过的单子能重新打开看当时的结论。

     只列不读——列表页只给日期/批次/文件名，点开才解析报告.json。
    只列本账号名下的：磁盘上还有别人的单据，不能靠「不知道路径」当权限。
    """
    from .models import 单据记录

    记录 = 单据记录.objects.filter(归属=request.user)[:50]
    批 = [{"日": r.日, "批": r.批, "文件": [r.文件名], "记录": r} for r in 记录]
    return render(request, "trips/历史.html", {"批次": 批})


@login_required(login_url="/登录")
def 历史详情(request, 日, 批):
    from .models import 单据记录

    # 归属校验必须发生在读盘之前：别人的批次一律当不存在，不回「无权限」
    if not 单据记录.objects.filter(归属=request.user, 日=日, 批=批).exists():
        return HttpResponse("没有这条留存记录", status=404)
    具体 = services.留存结论(日, 批)
    if 具体 is None:
        return HttpResponse("没有这条留存记录", status=404)
    原件 = services.留存原件(日, 批)
    return render(request, "trips/历史详情.html", {
        "日": 日, "批": 批,
        "报告": 具体,
        "原件": 原件.name if 原件 else None,
        "报错": [],
    })


@login_required(login_url="/登录")
def 历史原件(request, 日, 批):
    """下载留存的原件。必须防目录穿越：日/批 只允许本地名。"""
    from .models import 单据记录

    if not 单据记录.objects.filter(归属=request.user, 日=日, 批=批).exists():
        return HttpResponse("没有这条留存记录", status=404)
    原 = services.留存原件(日, 批)
    if 原 is None:
        return HttpResponse("没有这条留存记录", status=404)
    return FileResponse(open(原, "rb"), as_attachment=True, filename=原.name)


@login_required(login_url="/登录")
def 导出(request):
    """判据 2：把体检结果导出成 xlsx。重新跑一遍判定再导出,
    不在会话里存状态——服务是无状态的, 重算一遍比缓存更可信。"""
    import io

    from django.http import HttpResponse

    选参 = (request.POST.get("选参") or "").strip()
    文本 = request.POST.get("参数") or ""
    if 选参:
        try:
            文本 = json.dumps(取参数(选参), ensure_ascii=False)
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)
    try:
        d = json.loads(文本)
    except Exception as e:
        return JsonResponse({"error": f"参数表 JSON 解析失败：{e}"}, status=400)

    f = request.FILES.get("单子")
    if not f:
        return JsonResponse({"error": "没上传报销单"}, status=400)
    后缀 = ("." + f.name.rsplit(".", 1)[-1].lower()) if "." in f.name else ""
    try:
        if 后缀 in 图片后缀:
            包, 错 = 体检图片(f, d)
        else:
            包, 错 = 体检真实(f, d, (request.POST.get("表名") or "").strip() or None)
    except Exception as e:
        return JsonResponse({"error": f"读取失败：{e}"}, status=400)
    if 包 is None:
        return JsonResponse({"error": "；".join(错)}, status=400)

    数据 = 导出xlsx(包, 包.get("单"), f.name)
    名 = f"体检报告-{f.name.rsplit('.', 1)[0]}.xlsx"
    r = HttpResponse(数据, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    from urllib.parse import quote
    r["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(名)}"
    return r
