# -*- coding: utf-8 -*-
"""Django 与判定引擎之间的唯一桥接层。

引擎（check.py / parse.py / 参数残缺.py）留在上一层，不复制、不改写，
避免两套判定逻辑漂移。此文件只做：JSON → 参数表、上传文件 → 报销单。
"""
import json
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

from django.conf import settings

ENGINE_DIR = str(Path(settings.BASE_DIR).parent)
if ENGINE_DIR not in sys.path:
    sys.path.insert(0, ENGINE_DIR)

from check import 参数表, 校验                      # noqa: E402
from parse import 读任何                             # noqa: E402
from 参数残缺 import 参数完整性                      # noqa: E402
import 接入真实单                                    # noqa: E402

允许后缀 = (".csv", ".xlsx", ".xlsm", ".xls")
图片后缀 = (".jpg", ".jpeg", ".png", ".heic", ".bmp", ".tif", ".tiff")
参数目录 = Path(ENGINE_DIR) / "参数库"


def _dec(v):
    """null 放行成 None。绝不 or 0——0 会算出「应发 0 元」再判不可报。"""
    return None if v is None else Decimal(str(v))


def 列参数库():
    """可选的学校参数表。真实单据靠这个决定用哪套限额，不必每次手贴 JSON。"""
    出 = []
    if 参数目录.is_dir():
        for f in sorted(参数目录.glob("*.json")):
            出.append((f.stem, f.name))
    return 出


def 取参数(名):
    路径 = 参数目录 / (名 if 名.endswith(".json") else 名 + ".json")
    if not 路径.is_file():
        raise FileNotFoundError(f"参数库没有「{名}」")
    return json.loads(路径.read_text(encoding="utf-8"))


def 载参数(d: dict):
    """JSON dict → (参数表, 原始 dict)。字段缺失保持 None，不补默认值。"""
    限额 = {}
    for k, v in (d.get("住宿限额") or {}).items():
        a, b = str(k).split("|")
        限额[(a, b)] = Decimal(str(v))
    return 参数表(
        住宿限额=限额,
        地区分类=d.get("地区分类") or {},
        伙食标准=_dec(d.get("伙食标准")),
        市内交通标准=_dec(d.get("市内交通标准")),
        报销时限天数=d.get("报销时限天数"),
        网约车口径=d.get("网约车口径"),
        职级映射=d.get("职级映射") or {},
    )


def 读上传(f):
    """UploadedFile → (报销单, 告警列表)。临时文件用完即删，不落盘。"""
    后缀 = os.path.splitext(getattr(f, "name", "") or "")[1].lower()
    if 后缀 not in 允许后缀:
        return None, [f"不支持的文件类型「{后缀 or '无后缀'}」，只收 CSV / XLSX"]
    fd, tmp = tempfile.mkstemp(suffix=后缀)
    os.close(fd)
    try:
        with open(tmp, "wb") as out:
            for chunk in f.chunks():
                out.write(chunk)
        return 读任何(tmp)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def 体检真实(f, d: dict, 表名=None):
    """真实单 + 参数 → 结论。参数由调用方给（各校不同）。"""
    后缀 = os.path.splitext(getattr(f, "name", "") or "")[1].lower()
    if 后缀 not in 允许后缀:
        return None, [f"不支持的文件类型「{后缀 or '无后缀'}」"]
    fd, tmp = tempfile.mkstemp(suffix=后缀)
    os.close(fd)
    try:
        with open(tmp, "wb") as out:
            for chunk in f.chunks():
                out.write(chunk)
        return 接入真实单.全流程(tmp, d, 表名), []
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def 体检图片(f, d: dict):
    """图片 → OCR → 判定。返回 (包, 错误列表)。

    OCR 在本地跑（Vision 或 rapidocr），单据不出机器。
    读不准的地方由 OCREntry 报成缺口，绝不静默补默认值。
    """
    import OCREntry

    后缀 = os.path.splitext(getattr(f, "name", "") or "")[1].lower()
    if 后缀 not in 图片后缀:
        return None, [f"不支持的图片类型「{后缀 or '无后缀'}」"]
    fd, tmp = tempfile.mkstemp(suffix=后缀)
    os.close(fd)
    try:
        with open(tmp, "wb") as out:
            for chunk in f.chunks():
                out.write(chunk)
        return OCREntry.判定(tmp, d), []
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def 体检(d: dict, 单) -> list:
    """跑一遍判定，返回结论列表（引擎原样返回 结论 对象）。"""
    参 = 载参数(d)
    return 校验(单, 参), 参数完整性(参).检查()


# ── 判据 2：体检报告导出 ──────────────────────────────────────────
def 报告行(包, 单):
    """把一次体检结果摊平成表格行，导出和留存共用同一份口径。"""
    行 = [["项目", "结论", "依据", "说明"]]
    for c in 包.get("结论") or []:
        行.append([c.项, c.判定, c.依据 or "", c.说明 or ""])
    if 包.get("缺口"):
        行.append([])
        行.append(["未能判定 / 需人工确认", "", "", ""])
        for 名, 后果 in 包["缺口"]:
            行.append([名, "存疑", "", 后果])
    return 行


def 导出xlsx(包, 单, 文件名=None) -> bytes:
    """体检结果 → xlsx 字节流。不写临时文件，直接进内存。"""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "体检报告"
    for r in 报告行(包, 单):
        ws.append(r)
    for c in ws[1]:
        c.font = Font(bold=True)
    for i, w in enumerate((28, 10, 34, 40), start=1):
        ws.column_dimensions[chr(64 + i)].width = w

    色 = {"可报": "E8F5E9", "不可报": "FFEBEE", "存疑": "FFF8E1", "未明示": "ECEFF1"}
    for row in ws.iter_rows(min_row=2):
        v = row[1].value
        if v in 色:
            for c in row:
                c.fill = PatternFill("solid", fgColor=色[v])

    ws2 = wb.create_sheet("单据信息")
    for k, v in (("文件名", 文件名 or ""),
                 ("报销人职级", getattr(单, "报销人职级", None)),
                 ("目的地", f"{getattr(单, '目的地省份', '') or ''}/{getattr(单, '目的地城市', '') or ''}"),
                 ("出发日", str(getattr(单, "出发日", "") or "")),
                 ("返程日", str(getattr(单, "返程日", "") or "")),
                 ("票据张数", len(getattr(单, "票据", []) or []))):
        ws2.append([k, v if v is not None else "（未填）"])
    ws2.column_dimensions["A"].width = 14
    ws2.column_dimensions["B"].width = 40

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ── 判据 3：单据留存 ─────────────────────────────────────────────
# 原则：只留「看得见的原件副本 + 这次判了什么」，不建数据库、不存用户身份。
# 每次体检一个目录：单据原件 + 报告 JSON + 报告 xlsx，出问题能回溯原始单据。
def 留存目录():
    return Path(os.environ.get("TRIP_RETAIN_DIR") or (Path(settings.BASE_DIR) / "留存"))


def 留存(f, 包, 单, 天=None):
    """把原件和本次报告存到 留存目录/YYYY-MM-DD/时间-文件名/ 下。

    返回留存路径（字符串）。留存失败必须抛异常——悄悄不存比不存更糟。
    """
    import datetime
    import shutil

    根 = 留存目录()
    日 = (天 or datetime.date.today()).strftime("%Y-%m-%d")
    时 = datetime.datetime.now().strftime("%H%M%S")
    原名 = Path(getattr(f, "name", "") or "单据").name
    目录 = 根 / 日 / f"{时}-{原名}"
    目录.mkdir(parents=True, exist_ok=False)

    # 1) 原件副本（唯一一次落盘，写完即定）
    # 注意：视图里 f.chunks() 可能已经被消费过，能 seek 就先回到开头
    try:
        f.seek(0)
    except Exception:
        pass
    件 = 目录 / 原名
    with open(件, "wb") as out:
        for chunk in f.chunks():
            out.write(chunk)

    # 2) 报告 JSON：判定结论 + 缺口，字段与 xlsx 同源
    (目录 / "报告.json").write_text(
        json.dumps({"文件": 原名, "结论": [
            {"项": c.项, "判定": c.判定, "依据": c.依据, "说明": c.说明} for c in 包.get("结论") or []
        ], "缺口": [{"项": g[0], "说明": g[1]} for g in 包.get("缺口") or []]},
            ensure_ascii=False, indent=2), encoding="utf-8")

    # 3) 报告 xlsx
    (目录 / "报告.xlsx").write_bytes(导出xlsx(包, 单, 原名))
    return str(目录)


def 留存清单(至多=50):
    """列出留存过的批次，给运维核对用。"""
    根 = 留存目录()
    if not 根.exists():
        return []
    出 = []
    for 日 in sorted(根.iterdir(), reverse=True):
        if not 日.is_dir():
            continue
        for 批 in sorted(日.iterdir(), reverse=True):
            if 批.is_dir():
                出.append({"日": 日.name, "批": 批.name,
                           "文件": [p.name for p in 批.iterdir()]})
                if len(出) >= 至多:
                    return 出
    return 出

def _本地名(名: str) -> bool:
    """留存目录只接受本地名，挡住 ``..`` 和路径分隔符。"""
    return bool(名) and 名 not in (".", "..") and "/" not in 名 and "\\" not in 名


def 留存结论(日: str, 批: str):
    """取一条留存的报告.json，给「历史记录」页回看。"""
    if not (_本地名(日) and _本地名(批)):
        return None
    路径 = 留存目录() / 日 / 批 / "报告.json"
    if not 路径.is_file():
        return None
    return json.loads(路径.read_text(encoding="utf-8"))


def 留存原件(日: str, 批: str):
    """历史页点开原件用。只返回路径与文件名，不读进内存。"""
    if not (_本地名(日) and _本地名(批)):
        return None
    目录 = 留存目录() / 日 / 批
    if not 目录.is_dir():
        return None
    for p in 目录.iterdir():
        if p.name not in ("报告.json", "报告.xlsx"):
            return p
    return None
