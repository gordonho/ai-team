# -*- coding: utf-8 -*-
"""Django 与判定引擎之间的唯一桥接层。

引擎（check.py / parse.py / 参数残缺.py）留在上一层，不复制、不改写，
避免两套判定逻辑漂移。此文件只做：JSON → 参数表、上传文件 → 报销单。
"""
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

允许后缀 = (".csv", ".xlsx", ".xlsm")


def _dec(v):
    """null 放行成 None。绝不 or 0——0 会算出「应发 0 元」再判不可报。"""
    return None if v is None else Decimal(str(v))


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


def 体检(d: dict, 单) -> list:
    """跑一遍判定，返回结论列表（引擎原样返回 结论 对象）。"""
    参 = 载参数(d)
    return 校验(单, 参), 参数完整性(参).检查()
