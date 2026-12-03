# -*- coding: utf-8 -*-
"""离线 OCR 适配层（多后端，按平台与可用性自动选）。

后端
  windows  Windows.Media.Ocr（Win10/11 自带）——零模型下载、全离线、不出院区网络。
  paddle   PaddleOCR（PP-OCRv4/v5，需 ``pip install paddleocr paddlepaddle``）——
           Linux/macOS/Windows 通用；首次识别会加载（或下载）模型，之后常驻内存。
  remote   远程 PaddleOCR-VL（GPUStack 的 /v1/chat/completions，只回文字、无坐标）。
  mineru   远程 MinerU 文档解析服务（/v1/tasks 异步任务）——给块级/单元格级 bbox，
           表格按 HTML 还原成行；CPU 上单页 3—10 秒（standard 档可能上百秒）。

选择顺序由 ``ZSAUDIT_OCR_BACKEND`` 控制：``auto``（默认）| ``windows`` | ``paddle`` |
``remote`` | ``mineru`` | ``none``。
  auto    Windows 上先试系统 OCR，不可用再试 PaddleOCR，再远程（VL → MinerU）。
  none    强制关闭 OCR（只读 PDF 文字层）——纯文本材料跑批、CI 里最省时间。

其它环境变量
  ZSAUDIT_PADDLE_LANG       识别语言，默认 ``ch``（简体中文）；纯英文材料可设 ``en``。
  ZSAUDIT_PADDLE_MODEL_DIR  **本地模型根目录**，其下有 ``det/`` ``rec/`` ``cls/`` 三个子目录
                            即使用本地模型（离线部署必需）；不设则用 PaddleOCR 默认缓存/
                            首次联网下载。完全离线环境还需设 ``PADDLE_PDX_CACHE_HOME``。
  ZSAUDIT_PADDLE_TIMEOUT    单页识别超时秒数，默认 300（首次加载模型慢，别给太小）。

实现要点
  · WinRT 异步 API 要求调用线程初始化 COM：每次识别都在独立线程里
    init_apartment() → 识别 → uninit_apartment()，否则实测偶尔返回空。
  · PaddleOCR 实例首次构造很贵且**不是线程安全的**，所以全局只建一个（惰性）+ 推理加锁串行；
    外层多页 OCR 本来就是线程池并发，串行化后由 Paddle 自身多线程吃满 CPU。
  · 坐标统一折算回 PDF point（72dpi）：识别在渲染图/嵌入图上进行，按 dpi 或像素比例换算，
    供红框标注与证据定位使用。
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import platform
import re
import sys
import threading
import time
from typing import Optional

from .models import Line, Word

_LOCK = threading.Lock()
_STATE = {"chosen": None, "available": False, "backend": "none",
          "reason": "", "last_error": "", "detail": ""}
_PADDLE = {"engine": None, "api": "", "version": "",
           "lock": threading.Lock(), "init_error": ""}

_BACKEND_ALIAS = {
    "auto": "auto", "": "auto",
    "windows": "windows", "win": "windows", "winrt": "windows", "windows-ocr": "windows",
    "paddle": "paddle", "paddleocr": "paddle", "paddle-ocr": "paddle", "ppocr": "paddle",
    "remote": "remote", "vl": "remote", "paddle-vl": "remote", "paddleocr-vl": "remote",
    "api": "remote", "gpustack": "remote",
    "mineru": "mineru", "mineru-api": "mineru", "docvortex": "mineru",
    "none": "none", "off": "none", "0": "none", "false": "none",
}

_CJK = r"\u3000-\u303f\u4e00-\u9fff\uff00-\uffef"

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OCR_YAML = os.path.join(_ROOT, "rules", "ocr.yaml")
AI_YAML = os.path.join(_ROOT, "rules", "ai.yaml")

_DEFAULT_CFG = {
    "backend": "auto",
    "remote": {"base_url": "", "api_key": "", "model": "PaddleOCR-VL-0.9B",
               "timeout": 180, "max_tokens": 2048, "max_side": 2200, "prompt": "OCR:"},
    "mineru": {"base_url": "", "api_key": "", "tier": "basic", "ocr_mode": "ocr",
               "timeout": 180, "max_side": 2200, "concurrency": 2},
}


def load_cfg() -> dict:
    """读 rules/ocr.yaml，缺失字段用内置默认补齐（删了文件也能跑）。"""
    cfg = json.loads(json.dumps(_DEFAULT_CFG))
    try:
        import yaml
        if os.path.exists(OCR_YAML):
            got = yaml.safe_load(open(OCR_YAML, encoding="utf-8")) or {}
            if isinstance(got, dict):
                if got.get("backend"):
                    cfg["backend"] = str(got["backend"])
                for sec in ("remote", "mineru"):
                    blk = got.get(sec) or {}
                    if isinstance(blk, dict):
                        cfg[sec].update({k: v for k, v in blk.items() if v is not None})
    except Exception:
        pass
    return cfg


def save_cfg(cfg: dict) -> dict:
    """写回 rules/ocr.yaml（只保留已知字段，避免把脏数据写进去）。"""
    import yaml
    cur = load_cfg()
    if cfg.get("backend"):
        cur["backend"] = str(cfg["backend"])
    rem = cfg.get("remote") or {}
    for k in ("base_url", "api_key", "model", "timeout", "max_tokens", "max_side", "prompt"):
        if k in rem and rem[k] not in (None, ""):
            cur["remote"][k] = rem[k]
    mnr = cfg.get("mineru") or {}
    for k in ("base_url", "api_key", "tier", "ocr_mode", "timeout", "max_side", "concurrency"):
        if k in mnr and mnr[k] not in (None, ""):
            cur["mineru"][k] = mnr[k]
    with open(OCR_YAML, "w", encoding="utf-8") as f:
        yaml.safe_dump(cur, f, allow_unicode=True, sort_keys=False)
    reload_backend()
    return cur


def reload_backend() -> None:
    """配置改动后让下一次识别重新选后端（页面切换不用重启服务）。"""
    with _LOCK:
        _STATE.update(chosen=None, available=False, backend="none", reason="", detail="")


def _remote_conf() -> dict:
    """远程后端参数；base_url / api_key 留空则沿用 rules/ai.yaml。"""
    rem = dict(load_cfg().get("remote") or {})
    base = (str(rem.get("base_url") or "")).strip()
    key = (str(rem.get("api_key") or "")).strip()
    if not base or not key:
        try:
            import yaml
            if os.path.exists(AI_YAML):
                ai = yaml.safe_load(open(AI_YAML, encoding="utf-8")) or {}
                base = base or str(ai.get("base_url") or "").strip()
                key = key or str(ai.get("api_key") or "").strip()
        except Exception:
            pass
    rem.update(base_url=base.rstrip("/"), api_key=key,
               model=str(rem.get("model") or "PaddleOCR-VL-0.9B"),
               timeout=float(rem.get("timeout") or 180),
               max_tokens=int(rem.get("max_tokens") or 2048),
               max_side=int(rem.get("max_side") or 2200),
               prompt=str(rem.get("prompt") or "OCR:"))
    return rem


def _mineru_conf() -> dict:
    """MinerU（文档解析服务）参数；base_url 留空则回落环境变量 / 内置默认地址。"""
    mnr = dict(load_cfg().get("mineru") or {})
    base = (str(mnr.get("base_url") or "")).strip()
    if not base:
        base = (os.environ.get("ZSAUDIT_MINERU_URL") or "").strip()
    base = base or "http://192.168.180.31:8000"
    try:
        timeout = float(mnr.get("timeout") or 180)
        max_side = int(mnr.get("max_side") or 2200)
        conc = max(1, min(4, int(mnr.get("concurrency") or 2)))
    except (TypeError, ValueError):
        timeout, max_side, conc = 180.0, 2200, 2
    tier = str(mnr.get("tier") or "basic").strip().lower()
    mode = str(mnr.get("ocr_mode") or "ocr").strip().lower()
    if mode not in ("auto", "txt", "ocr"):
        mode = "ocr"
    mnr.update(base_url=base.rstrip("/"), api_key=str(mnr.get("api_key") or "").strip(),
               tier=tier if tier in ("flash", "basic", "standard", "advanced") else "basic",
               ocr_mode=mode, timeout=timeout, max_side=max_side, concurrency=conc)
    return mnr


def _clean(text: str) -> str:
    """中文场景去掉 CJK 字符间被插入的空格，保留英文词间空格。"""
    text = (text or "").strip()
    text = re.sub(rf"(?<=[{_CJK}])\s+(?=[{_CJK}])", "", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text


def _requested() -> str:
    raw = (os.environ.get("ZSAUDIT_OCR_BACKEND") or "").strip().lower()
    if not raw:                       # 环境变量优先，其次 rules/ocr.yaml（页面可改）
        raw = str(load_cfg().get("backend") or "auto").strip().lower()
    return _BACKEND_ALIAS.get(raw, "auto")


# ------------------------------------------------------------------ 后端探测

def _probe_windows() -> tuple[bool, str]:
    try:
        from winrt.windows.media.ocr import OcrEngine  # noqa: F401
        from winrt.windows.storage import StorageFile  # noqa: F401
        from winrt.windows.graphics.imaging import BitmapDecoder  # noqa: F401
        return True, "Windows 系统 OCR"
    except Exception as e:
        return False, f"未安装 Windows OCR 绑定（{type(e).__name__}）"


def _probe_paddle() -> tuple[bool, str]:
    try:
        import paddleocr  # noqa: F401
    except Exception as e:
        return False, f"未安装 paddleocr（{type(e).__name__}）"
    try:
        import paddle  # noqa: F401
    except Exception as e:
        return False, f"paddleocr 已装但缺少 paddlepaddle 运行时（{type(e).__name__}）"
    ver = getattr(paddleocr, "__version__", "?")
    return True, f"PaddleOCR {ver}"


def _probe_remote() -> tuple[bool, str]:
    """远程 PaddleOCR-VL：/models 能连上且模型在列表里才算可用。"""
    c = _remote_conf()
    if not c["base_url"]:
        return False, "未配置远程接口地址"
    try:
        import urllib.request
        headers = {"Authorization": "Bearer " + c["api_key"]} if c["api_key"] else {}
        req = urllib.request.Request(c["base_url"] + "/models", headers=headers)
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read().decode("utf-8"))
        ids = [str(m.get("id", "")) for m in (d.get("data") or [])]
        if ids and c["model"] not in ids:
            return False, f"远程模型 {c['model']} 不在可用列表"
        return True, f"远程 PaddleOCR-VL（{c['model']}）"
    except Exception as e:
        return False, f"连不上远程 OCR {c['base_url']}：{type(e).__name__}"


def _probe_mineru() -> tuple[bool, str]:
    """MinerU：/v1/health 通 + 配置的 tier 在 /v1/tiers 里才算可用。"""
    c = _mineru_conf()
    try:
        import urllib.request
        headers = {"Authorization": "Bearer " + c["api_key"]} if c["api_key"] else {}
        req = urllib.request.Request(c["base_url"] + "/v1/health", headers=headers)
        with urllib.request.urlopen(req, timeout=10) as r:
            h = json.loads(r.read().decode("utf-8"))
        req2 = urllib.request.Request(c["base_url"] + "/v1/tiers", headers=headers)
        with urllib.request.urlopen(req2, timeout=10) as r:
            t = json.loads(r.read().decode("utf-8"))
        tiers = [str(x.get("id", "")) for x in (t.get("data") or [])]
        if tiers and c["tier"] not in tiers:
            return False, f"MinerU 不支持档位 {c['tier']}（可用：{'/'.join(tiers)}）"
        ver = str(h.get("version") or "?")
        dev = (h.get("runtime") or {}).get("device", "")
        return True, f"MinerU {ver}（{c['tier']} 档{('/' + dev) if dev else ''}）"
    except Exception as e:
        return False, f"连不上 MinerU {c['base_url']}：{type(e).__name__}"


def _choose() -> str:
    """选定后端（只探测 import / 一次 /models），结果缓存。返回 "" 表示不可用。"""
    if _STATE["chosen"] is not None:
        return _STATE["chosen"]
    with _LOCK:
        if _STATE["chosen"] is not None:
            return _STATE["chosen"]
        req = _requested()
        if req == "none":
            order: list[str] = []
        elif req == "auto":
            order = (["windows", "paddle"] if sys.platform == "win32" else ["paddle"])
            if _remote_conf()["base_url"]:
                order.append("remote")
            order.append("mineru")       # 本机都不可用时才轮到远程文档服务
        else:
            order = [req]
        reasons = []
        for name in order:
            if name == "windows":
                ok, why = _probe_windows()
            elif name == "paddle":
                ok, why = _probe_paddle()
            elif name == "mineru":
                ok, why = _probe_mineru()
            else:
                ok, why = _probe_remote()
            if ok:
                _STATE.update(chosen=name, available=True, backend=name, detail=why)
                return name
            reasons.append(f"{name}: {why}")
        _STATE.update(
            chosen="", available=False, backend="none", detail="",
            reason="；".join(reasons) or "OCR 已关闭（backend=none）")
        return ""


# ------------------------------------------------------------------ Windows 后端

async def _win_recognize(path: str, scale: float):
    from winrt.windows.storage import StorageFile, FileAccessMode
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("系统未安装中文 OCR 语言包")
    f = await StorageFile.get_file_from_path_async(path)
    stream = await f.open_async(FileAccessMode.READ)
    dec = await BitmapDecoder.create_async(stream)
    bmp = await dec.get_software_bitmap_async()
    res = await engine.recognize_async(bmp)

    lines: list[Line] = []
    for ln in res.lines:
        words: list[Word] = []
        for w in ln.words:
            r = w.bounding_rect
            words.append(Word(_clean(w.text), r.x / scale, r.y / scale,
                              (r.x + r.width) / scale, (r.y + r.height) / scale))
        if not words:
            continue
        txt = _clean(ln.text)
        if not txt:
            continue
        lines.append(Line(txt,
                          min(w.x0 for w in words), min(w.y0 for w in words),
                          max(w.x1 for w in words), max(w.y1 for w in words), words))
    return "\n".join(l.text for l in lines), lines


def _win_page(path: str, scale: float):
    """在独立线程里初始化 COM 后识别（WinRT 要求）。"""
    init = unin = None
    try:
        import winrt.system as ws
        init = getattr(ws, "init_apartment", None)
        unin = getattr(ws, "uninit_apartment", None)
    except Exception:
        pass
    try:
        if init:
            init()
        return asyncio.run(_win_recognize(path, scale))
    finally:
        if unin:
            try:
                unin()
            except Exception:
                pass


# ------------------------------------------------------------------ Paddle 后端

def _paddle_model_dirs() -> dict:
    """本地模型目录（离线部署）：根目录下 det/rec/cls 子目录存在即传入。"""
    root = (os.environ.get("ZSAUDIT_PADDLE_MODEL_DIR") or "").strip()
    v3: dict = {}
    v2: dict = {}
    if root and os.path.isdir(root):
        pairs = (("det", "text_detection_model_dir", "det_model_dir"),
                 ("rec", "text_recognition_model_dir", "rec_model_dir"),
                 ("cls", "textline_orientation_model_dir", "cls_model_dir"))
        for sub, k3, k2 in pairs:
            p = os.path.join(root, sub)
            if os.path.isdir(p):
                v3[k3] = p
                v2[k2] = p
    return {"v3": v3, "v2": v2}


def _paddle_engine():
    """惰性构造 PaddleOCR（兼容 3.x / 2.x 参数），全局单例。"""
    if _PADDLE["engine"] is not None:
        return _PADDLE["engine"]
    with _PADDLE["lock"]:
        if _PADDLE["engine"] is not None:
            return _PADDLE["engine"]
        import paddleocr
        # ARM64 Linux：官方 paddlepaddle aarch64 wheel 在 PaddleX 批次管线里会
        # SIGSEGV（单线程原始 predictor 正常）。ZSAUDIT_PADDLE_ARM_COMPAT=1 时
        # 改用本项目内置的等价实现（同一份模型，自实现前后处理）。
        if (os.environ.get("ZSAUDIT_PADDLE_ARM_COMPAT") or "").strip() in ("1", "true", "yes") \
                or (platform.machine() in ("aarch64", "arm64")
                    and not os.environ.get("ZSAUDIT_PADDLE_NO_ARM_COMPAT")):
            try:
                from core import paddle_ocr_arm as _arm
                eng = _arm.PaddleOCR()
                _PADDLE.update(engine=eng, version="arm-compat", init_error="")
                return eng
            except Exception as e:       # 补丁不可用则退回官方实现
                _PADDLE["arm_compat_error"] = f"{type(e).__name__}: {e}"
        lang = (os.environ.get("ZSAUDIT_PADDLE_LANG") or "ch").strip() or "ch"
        dirs = _paddle_model_dirs()
        attempts = [
            {"lang": lang, "use_textline_orientation": True, **dirs["v3"]},  # 3.x
            {"lang": lang, "use_angle_cls": True, **dirs["v2"]},             # 2.x
            {"lang": lang},
        ]
        errs = []
        for kw in attempts:
            try:
                eng = paddleocr.PaddleOCR(**kw)
            except Exception as e:          # 参数不被该版本接受 → 换下一组
                errs.append(f"{type(e).__name__}: {e}")
                continue
            _PADDLE.update(engine=eng, version=getattr(paddleocr, "__version__", "?"),
                           init_error="")
            return eng
        _PADDLE["init_error"] = "PaddleOCR 初始化失败：" + (errs[-1] if errs else "未知错误")
        raise RuntimeError(_PADDLE["init_error"])


def _poly_bbox(poly):
    xs = [float(p[0]) for p in poly]
    ys = [float(p[1]) for p in poly]
    return min(xs), min(ys), max(xs), max(ys)


def _get_field(data, *names):
    """从 dict / Result 对象里取字段（3.x 的 Result 既可 .json 也可下标访问）。"""
    for n in names:
        try:
            v = data.get(n) if hasattr(data, "get") else data[n]
        except Exception:
            continue
        if v is not None:
            return v
    return None


def _rows_from_v3(outs) -> list[tuple[str, float, object]]:
    """PaddleOCR 3.x：结果对象 → rec_texts / rec_scores / rec_polys。"""
    rows: list[tuple[str, float, object]] = []
    if not isinstance(outs, (list, tuple)):
        outs = [outs] if outs is not None else []
    for obj in outs:
        data = obj
        j = getattr(obj, "json", None)
        if isinstance(j, str):
            try:
                j = json.loads(j)
            except Exception:
                j = None
        if isinstance(j, dict):
            data = j.get("res", j)
        texts = _get_field(data, "rec_texts") or []
        scores = _get_field(data, "rec_scores") or []
        polys = _get_field(data, "rec_polys", "dt_polys")
        for i, t in enumerate(texts):
            if polys is None or i >= len(polys):
                continue
            rows.append((str(t), float(scores[i]) if i < len(scores) else 0.0, polys[i]))
    return rows


def _rows_from_v2(res) -> list[tuple[str, float, object]]:
    """PaddleOCR 2.x：[[ [四点框, (文本, 置信度)], ... ]]，兼容单图/多图嵌套。"""
    rows: list[tuple[str, float, object]] = []

    def walk(node) -> None:
        if not node:
            return
        if (isinstance(node, (list, tuple)) and len(node) == 2
                and isinstance(node[1], (list, tuple)) and node[1]
                and isinstance(node[1][0], str)):
            score = node[1][1] if len(node[1]) > 1 and node[1][1] is not None else 0.0
            rows.append((node[1][0], float(score), node[0]))
            return
        if isinstance(node, (list, tuple)):
            for x in node:
                walk(x)

    walk(res)
    return rows


def _paddle_page(path: str, scale: float):
    eng = _paddle_engine()
    rows: list[tuple[str, float, object]] = []
    with _PADDLE["lock"]:        # 同一实例并发推理不安全，串行
        api = _PADDLE["api"]
        if api in ("", "predict") and hasattr(eng, "predict"):
            try:
                rows = _rows_from_v3(eng.predict(path))
                api = _PADDLE["api"] = "predict"
            except Exception as e:
                _PADDLE["last_predict_error"] = f"{type(e).__name__}: {e}"
                rows = []
        # predict 抛异常（3.x 早期版本/参数不认）才回退 2.x 的 ocr()；
        # 空页（predict 正常返回 0 行）不重复跑一遍，省一次推理
        if not rows and api != "predict":
            try:
                rows = _rows_from_v2(eng.ocr(path, cls=True))
            except TypeError:
                rows = _rows_from_v2(eng.ocr(path))
            _PADDLE["api"] = "ocr"

    lines: list[Line] = []
    for txt, _score, poly in rows:
        t = _clean(txt)
        if not t:
            continue
        try:
            x0, y0, x1, y1 = _poly_bbox(poly)
        except Exception:
            continue
        x0, x1 = x0 / scale, x1 / scale
        y0, y1 = y0 / scale, y1 / scale
        w = Word(t, x0, y0, x1, y1)
        lines.append(Line(t, x0, y0, x1, y1, [w]))
    # Paddle 的返回顺序不保证阅读序；按「行高吸附后先上后下、先左后右」排一遍
    lines.sort(key=lambda l: (round(l.y0 / 10.0), l.x0))
    return "\n".join(l.text for l in lines), lines


# ------------------------------------------------------------------ 远程 PaddleOCR-VL

_TAG_CELL = re.compile(r"</?(?:fcel|ecel|lcel|ucel|xcel|tcel)>", re.I)
_TAG_ANY = re.compile(r"</?[a-zA-Z]{2,10}>")
_NOISE_LINE = re.compile(r"^[\s|:：\-—_·.、,，]+$")


def _collapse_units(units: list[str], max_rep: int = 2) -> list[str]:
    """折叠连续重复的同一片段（退化循环："| 性别 | 性别 | 性别 …"）。"""
    out: list[str] = []
    last, run = None, 0
    for u in units:
        if last is not None and u == last:
            run += 1
            if run >= max_rep:
                continue
        else:
            last, run = u, 1
        out.append(u)
    return out


def vl_text(content: str) -> list[str]:
    """PaddleOCR-VL 的回复 → 按行切的文本行。

    兼容它自带的表格标记：``<fcel>`` 单元格、``<nl>`` 换行、``<lcel>/<ucel>/<ecel>`` 定位标记。
    先拆单元格并折叠退化重复（实测部分截图会输出几十个「| 性别 |」），再丢空行/分隔行。
    """
    t = (content or "")
    t = re.sub(r"<nl>|</?br\s*/?>", "\n", t, flags=re.I)
    t = _TAG_CELL.sub("\t", t)
    t = _TAG_ANY.sub("", t)
    rows: list[str] = []
    for raw in t.splitlines():
        # 单元格分隔：<fcel> 已换成 \t；它偶尔也用 "|" 分隔（退化时会输出几十个「| 性别」）
        cells = [_clean(c) for c in re.split(r"[\t|]", raw)]
        cells = [c for c in cells if c and not _NOISE_LINE.match(c)]
        cells = _collapse_units(cells)
        if not cells:
            continue
        line = _clean(" ".join(cells))
        if not line or len(line) > 1000:
            continue
        if rows and line == rows[-1]:      # 同一行反复刷屏 → 折叠
            continue
        rows.append(line)
    return rows


def _remote_page(path: str, scale: float):
    """远程 PaddleOCR-VL 识别一页（图片 → 文字行）。

    模型只回文字、不给坐标，所以按行序把图纵向均分成条带当证据框；
    因为拿不到逐字像素，ink 不计算（保持 -1，规则层不会据它判「已打码」）。
    """
    import urllib.request
    from PIL import Image

    cfg = _remote_conf()
    if not cfg["base_url"]:
        raise RuntimeError("未配置远程 OCR 接口（rules/ocr.yaml → remote.base_url）")

    with Image.open(path) as src:
        im = src.convert("RGB")
    W, H = im.size
    f = 1.0
    if max(W, H) > cfg["max_side"]:
        f = cfg["max_side"] / float(max(W, H))
        im = im.resize((max(1, int(W * f)), max(1, int(H * f))), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()

    body = {
        "model": cfg["model"], "temperature": 0, "max_tokens": cfg["max_tokens"],
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}},
            {"type": "text", "text": cfg["prompt"]},
        ]}],
    }
    headers = {"Content-Type": "application/json"}
    if cfg["api_key"]:
        headers["Authorization"] = "Bearer " + cfg["api_key"]
    req = urllib.request.Request(cfg["base_url"] + "/chat/completions",
                                 data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=cfg["timeout"]) as r:
        d = json.loads(r.read().decode("utf-8"))
    content = ((d.get("choices") or [{}])[0].get("message") or {}).get("content", "")
    rows = vl_text(content)
    if not rows:
        return "", []

    # 坐标换算回「渲染图原始像素」：_ocr_one_image 会按 dpi/72 折回 PDF point
    W0, H0 = W, H
    band = H0 / float(len(rows))
    lines: list[Line] = []
    for i, txt in enumerate(rows):
        y0, y1 = i * band, min(H0, (i + 1) * band)
        w = Word(txt, 0.0, y0, float(W0), y1)
        lines.append(Line(txt, 0.0, y0, float(W0), y1, [w]))
    return "\n".join(rows), lines


# ------------------------------------------------------------------ MinerU 文档解析服务

_MINERU_SEM = {"sem": None, "size": 0}
_MINERU_TAG = re.compile(r"<[^>]{1,200}>")
_CELL_WEIGHT_ASCII = 0.55


def _mineru_sem():
    """限制同时提交到 MinerU 的任务数（服务端 max_concurrent_jobs 通常只有 1—2）。

    多页 OCR 是线程池跑的，不限流会把任务全塞进服务端队列，等半天才开始解析。
    """
    with _LOCK:
        size = _mineru_conf()["concurrency"]
        if _MINERU_SEM["sem"] is None or _MINERU_SEM["size"] != size:
            _MINERU_SEM["sem"] = threading.Semaphore(size)
            _MINERU_SEM["size"] = size
        return _MINERU_SEM["sem"]


def _mineru_call(url: str, payload=None, headers=None, method=None, timeout=120, raw=None):
    """薄封装：JSON 进 / JSON 或 bytes 出。"""
    import urllib.request
    h = dict(headers or {})
    body = raw
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
        ctype = r.headers.get("Content-Type", "")
    if "json" in ctype:
        return json.loads(data.decode("utf-8"))
    return data


def _html_table_rows(html: str) -> list[list[str]]:
    """表格 HTML → 行×单元格文本（丢掉 <img>、保留单元格里的字）。"""
    rows: list[list[str]] = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html or "", flags=re.S | re.I):
        cells: list[str] = []
        for td in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, flags=re.S | re.I):
            txt = _MINERU_TAG.sub(" ", td)
            txt = _clean(re.sub(r"\s+", " ", txt).strip())
            cells.append(txt)
        if any(c for c in cells):
            rows.append(cells)
    return rows


def _split_words(txt: str, box: tuple[float, float, float, float]) -> list[Word]:
    """把一个整行/整行单元格按字宽估算切成「逐字词框」。

    MinerU 只给到行（或表格整体）级别的 bbox，而打码判定（C5c）要逐字墨迹：
    没有单字框就没法用像素区分「张伟」和灰块被读成的「张一」。
    中文按字等宽、ASCII 按 0.55 字宽近似分摊行宽——足以覆盖到正确的像素区域，
    又不至于像逐像素切分那样把邻近单元格的字框进来。
    """
    x0, y0, x1, y1 = box
    units: list[str] = []
    for ch in (txt or ""):
        if ch.isspace():
            units.append(" ")
        elif ord(ch) < 128:
            if units and ord(units[-1][-1]) < 128 and units[-1] != " ":
                units[-1] += ch
            else:
                units.append(ch)
        else:
            units.append(ch)
    total = sum(_CELL_WEIGHT_ASCII if u != " " and ord(u[-1]) < 128 else (0.35 if u == " " else 1.0)
                for u in units) or 1.0
    w = max(x1 - x0, 1.0)
    out: list[Word] = []
    acc = 0.0
    for u in units:
        wt = _CELL_WEIGHT_ASCII if u != " " and ord(u[-1]) < 128 else (0.35 if u == " " else 1.0)
        cx0 = x0 + w * acc / total
        acc += wt
        cx1 = x0 + w * acc / total
        if u.strip():
            out.append(Word(u, cx0, y0, cx1, y1))
    return out


def _mineru_lines(mj: dict, W: int, H: int, markdown: str = "") -> list[Line]:
    """middle_json → Line 列表（像素坐标，未折算，调用方按需除缩放比）。"""
    lines: list[Line] = []
    pages = mj.get("pages") or []
    for pg in pages:
        for b in (pg.get("blocks") or []):
            bb = b.get("bbox") or [0.0, 0.0, 1.0, 1.0]
            bx0, by0, bx1, by1 = (bb[0] * W, bb[1] * H, bb[2] * W, bb[3] * H)
            btype = str(b.get("type") or "")
            if btype == "table":
                html = ""
                for c in (b.get("content") or []):
                    if isinstance(c, dict) and str(c.get("content") or "").lstrip().startswith("<table"):
                        html = str(c["content"])
                        break
                rows = _html_table_rows(html)
                n = max(len(rows), 1)
                rh = max(by1 - by0, 1.0) / n
                for i, cells in enumerate(rows):
                    txt = _clean(" ".join(c for c in cells if c))
                    if not txt or len(txt) > 1200:
                        continue
                    box = (bx0, by0 + i * rh, bx1, by0 + (i + 1) * rh)
                    lines.append(Line(txt, box[0], box[1], box[2], box[3],
                                      _split_words(txt, box)))
                continue
            parts: list[str] = []
            for c in (b.get("content") or []):
                if isinstance(c, dict):
                    if c.get("type") in (None, "text", "equation", ""):
                        parts.append(str(c.get("content") or ""))
                elif c:
                    parts.append(str(c))
            txt = _clean(" ".join(p for p in parts if p))
            if not txt or len(txt) > 1200:
                continue
            box = (bx0, by0, bx1, by1)
            lines.append(Line(txt, box[0], box[1], box[2], box[3], _split_words(txt, box)))

    if not lines and markdown:      # 极端兜底：只有 markdown 时按纵向条带均分
        rows = [r for r in (s.strip() for s in markdown.splitlines()) if r]
        rows = [re.sub(r"^#+\s*", "", r) for r in rows]
        rows = [_MINERU_TAG.sub("", r).strip() for r in rows]
        rows = [r for r in rows if r and not r.startswith("![](")]
        band = H / float(max(len(rows), 1))
        for i, txt in enumerate(rows):
            box = (0.0, i * band, float(W), (i + 1) * band)
            lines.append(Line(txt, box[0], box[1], box[2], box[3], _split_words(txt, box)))
    lines.sort(key=lambda l: (round(l.y0 / 12.0), l.x0))
    return lines


def _mineru_page(path: str, scale: float):
    """MinerU（/v1/tasks 异步任务）识别一页图片。

    流程：提交任务（文件名叫什么就按什么解析）→ PUT 上传 → 轮询 → 下 zip 取 middle_json。
    与 PaddleOCR-VL 不同，MinerU 会给块级/单元格级 bbox，所以证据框能落在正确位置；
    但粒度是「行」而不是逐字，逐字框只能按字宽估算（见 _split_words），
    于是**不算墨迹**（见 ocr_png：估算框罩不到笔画时 ink≈0，会把真名误判成已打码）。
    """
    from PIL import Image

    cfg = _mineru_conf()
    with Image.open(path) as src:
        im = src.convert("RGB")
    W0, H0 = im.size
    f = 1.0
    if max(W0, H0) > cfg["max_side"]:
        f = cfg["max_side"] / float(max(W0, H0))
        im = im.resize((max(1, int(W0 * f)), max(1, int(H0 * f))), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    data = buf.getvalue()
    name = os.path.basename(path) or "page.png"
    if not re.search(r"\.(png|jpe?g|webp|bmp|tiff?)$", name, re.I):
        name += ".png"

    headers = {"Authorization": "Bearer " + cfg["api_key"]} if cfg["api_key"] else {}
    t0 = time.time()
    sem = _mineru_sem()
    sem.acquire()
    try:
        cr = _mineru_call(cfg["base_url"] + "/v1/tasks", payload={
            "tier": cfg["tier"], "ocr_mode": cfg["ocr_mode"],
            "output_formats": ["default"],
            "files": [{"file_name": name, "bytes": len(data)}],
        }, headers=headers, timeout=60)
        tid = cr.get("task_id") or ""
        files = cr.get("files") or []
        if not tid or not files:
            raise RuntimeError("MinerU 未返回任务号")
        up = (files[0].get("upload") or {})
        if up.get("url"):
            _mineru_call(up["url"], raw=data, headers=up.get("headers") or {},
                         method="PUT", timeout=120)
        while time.time() - t0 < cfg["timeout"]:
            d = _mineru_call(cfg["base_url"] + "/v1/tasks/" + tid, headers=headers, timeout=60)
            st = str(d.get("status") or "")
            if st in ("completed", "partial", "failed", "canceled"):
                f0 = (d.get("files") or [{}])[0]
                url = f0.get("result_url")
                if st == "failed" or not url:
                    err = f0.get("error") or d.get("error") or {}
                    raise RuntimeError(f"MinerU 解析失败：{err.get('message') or st}")
                raw = _mineru_call(url, headers=headers, timeout=cfg["timeout"])
                break
            time.sleep(1.0)
        else:
            raise RuntimeError(f"MinerU 解析超时（{int(cfg['timeout'])}s）")
    finally:
        sem.release()

    if not isinstance(raw, (bytes, bytearray)):
        raise RuntimeError("MinerU 结果不可下载")
    import zipfile
    mj: dict = {}
    markdown = ""
    try:
        with zipfile.ZipFile(io.BytesIO(bytes(raw))) as z:
            names = z.namelist()
            for cand in ("middle_json.json", "middle.json"):
                if cand in names:
                    mj = json.loads(z.read(cand).decode("utf-8"))
                    break
            if "markdown.md" in names:
                markdown = z.read("markdown.md").decode("utf-8", "ignore")
    except zipfile.BadZipFile:
        raise RuntimeError("MinerU 返回的不是 zip 包")

    # 坐标：归一化 → 上传图像素 → 原图像素（_annotate_ink / 规则按原图像素处理）
    W, H = im.size
    lines = _mineru_lines(mj, W, H, markdown)
    if f != 1.0:
        for ln in lines:
            for w in ln.words:
                w.x0, w.x1 = w.x0 / f, w.x1 / f
                w.y0, w.y1 = w.y0 / f, w.y1 / f
            ln.x0, ln.x1 = ln.x0 / f, ln.x1 / f
            ln.y0, ln.y1 = ln.y0 / f, ln.y1 / f
    if not lines:
        return "", []
    return "\n".join(l.text for l in lines), lines


# ------------------------------------------------------------------ 统一入口

def _run_bounded(fn, timeout: float):
    box: dict = {}

    def target():
        try:
            box["r"] = fn()
        except BaseException as e:
            box["e"] = f"{type(e).__name__}: {e}"

    th = threading.Thread(target=target, daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        return None, "OCR 超时"
    if "e" in box:
        return None, box["e"]
    return box.get("r"), ""


def _annotate_ink(path: str, lines: list[Line], scale: float) -> None:
    """给每个词算「黑色墨迹占比」（灰度 <80 的像素比例）。

    医院系统截图里的姓名打码是**均匀灰块**（灰度 ≈160—200），真实文字是黑字
    （带抗锯齿，仍有 10%—30% 的像素 <80）。OCR 会把灰块读成汉字（实测
    「刘**」→「刘一」、「许**」→「许到」、「章▮▮」→「章 0」），
    只靠文字无法区分「张伟」与「张**」；像素是这里唯一可靠的判据。
    纯文字层（PDF 自带文字）没有像素，ink 保持 -1，规则层据此放行。
    """
    try:
        from PIL import Image
    except Exception:      # 没装 Pillow 时退化为只按文字判断
        return
    try:
        with Image.open(path) as im:
            g = im.convert("L")
            W, H = g.size
            for ln in lines:
                for w in ln.words:
                    x0 = max(0, int(w.x0 * scale))
                    y0 = max(0, int(w.y0 * scale))
                    x1 = min(W, int(w.x1 * scale + 0.999))
                    y1 = min(H, int(w.y1 * scale + 0.999))
                    if x1 - x0 < 2 or y1 - y0 < 2:
                        continue
                    h = g.crop((x0, y0, x1, y1)).histogram()
                    total = (x1 - x0) * (y1 - y0)
                    if not total:
                        continue
                    w.ink = round(sum(h[:80]) / total, 3)
    except Exception:
        return


def ocr_png(path: str, dpi: int = 200) -> Optional[tuple[str, list[Line], int]]:
    """对渲染出的 PNG 做 OCR，返回 (text, lines, 耗时 ms)；失败返回 None。"""
    backend = _choose()
    if not backend:
        return None
    path = os.path.abspath(path)          # WinRT 只接受绝对路径，相对路径会报无效字符
    if not os.path.exists(path):
        _STATE["last_error"] = f"文件不存在：{path}"
        return None
    scale = dpi / 72.0
    t0 = time.time()

    if backend == "windows":
        got, err = _run_bounded(lambda: _win_page(path, scale), 90)
    elif backend == "remote":
        got, err = _run_bounded(lambda: _remote_page(path, scale),
                                float(_remote_conf()["timeout"]) + 20)
    elif backend == "mineru":
        got, err = _run_bounded(lambda: _mineru_page(path, scale),
                                float(_mineru_conf()["timeout"]) + 30)
    else:
        try:
            timeout = float(os.environ.get("ZSAUDIT_PADDLE_TIMEOUT") or 300)
        except ValueError:
            timeout = 300.0
        got, err = _run_bounded(lambda: _paddle_page(path, scale), timeout)

    if err:
        _STATE["last_error"] = err
        return None
    if not got:
        _STATE["last_error"] = "OCR 无返回"
        return None
    text, lines = got
    if not lines:
        _STATE["last_error"] = "OCR 未识别到文字（页面可能无正文或图片过小）"
        return None
    if backend not in ("remote", "mineru"):
        # 远程 VL 无坐标、MinerU 只有行级/表格级 bbox（逐字框是按字宽估算的），
        # 估算框罩不到真实笔画时 ink 会掉到 0，把「张伟」误判成「已打码」而漏报，
        # 所以这两种后端一律不算墨迹（ink 保持 −1，规则层按纯文字判定）。
        _annotate_ink(path, lines, scale)
    if backend == "mineru":
        _STATE["detail"] = _STATE.get("detail") or "MinerU"
    return text, lines, int((time.time() - t0) * 1000)

def self_test() -> dict:
    """用一张内置合成图跑一遍当前后端，给页面「保存并测试」用。

    图里写死「患者列表 / 姓名：张三 / 病案号…」，既能验证是否出文字，
    也能顺带看出中文识别质量（远程模型第一次加载模型会慢，属正常）。
    """
    tmp = ""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception as e:
        return {"ok": False, "detail": f"缺少 Pillow：{type(e).__name__}"}
    try:
        img = Image.new("RGB", (900, 260), "white")
        draw = ImageDraw.Draw(img)
        font = None
        for p in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf",
                  "C:/Windows/Fonts/simsun.ttc", "/System/Library/Fonts/PingFang.ttc"):
            if os.path.exists(p):
                try:
                    font = ImageFont.truetype(p, 30)
                    break
                except Exception:
                    font = None
        rows = ["患者列表", "姓名：张三    性别：男    年龄：45岁", "病案号：A2026001"]
        y = 30
        for t in rows:
            if font is not None:
                draw.text((40, y), t, fill="black", font=font)
            else:
                draw.text((40, y), t, fill="black")
            y += 70
        import tempfile
        fd, tmp = tempfile.mkstemp(suffix=".png", prefix="zs_ocr_")
        os.close(fd)
        img.save(tmp, "PNG")
        got = ocr_png(tmp, dpi=72)
        st = status()
        if not got:
            return {"ok": False, "backend": st.get("backend"),
                    "detail": _STATE.get("last_error") or "OCR 无返回"}
        text, lines, ms = got
        return {"ok": True, "backend": st.get("backend"), "ms": ms,
                "lines": len(lines), "text": text[:200],
                "detail": st.get("detail") or ""}
    except Exception as e:
        return {"ok": False, "detail": f"{type(e).__name__}: {e}"}
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def status() -> dict:
    backend = _choose()
    mode = _requested()
    common = {"last_error": _STATE.get("last_error", ""), "mode": mode}
    if backend == "windows":
        return {"available": True, "backend": "windows-ocr", "lang": "zh-Hans-CN",
                "detail": _STATE.get("detail", ""), **common}
    if backend == "paddle":
        lang = (os.environ.get("ZSAUDIT_PADDLE_LANG") or "ch").strip() or "ch"
        detail = _STATE.get("detail", "")
        if _PADDLE.get("init_error"):
            detail = _PADDLE["init_error"]
        return {"available": True, "backend": "paddleocr", "lang": lang,
                "detail": detail, **common}
    if backend == "remote":
        return {"available": True, "backend": "paddleocr-vl",
                "model": _remote_conf()["model"],
                "detail": _STATE.get("detail", ""), **common}
    if backend == "mineru":
        c = _mineru_conf()
        return {"available": True, "backend": "mineru",
                "model": f"MinerU（{c['tier']}）", "detail": _STATE.get("detail", ""), **common}
    return {"available": False, "backend": "none",
            "reason": _STATE.get("reason", ""), **common}


def options() -> list[dict]:
    """给页面下拉用：每个后端的可用性与原因（不改当前选择）。"""
    w_ok, w_why = _probe_windows()
    p_ok, p_why = _probe_paddle()
    r_ok, r_why = _probe_remote()
    m_ok, m_why = _probe_mineru()
    return [
        {"id": "auto", "label": "自动选择", "available": w_ok or p_ok or r_ok or m_ok,
         "detail": "Windows 优先，其次 PaddleOCR / PaddleOCR-VL / MinerU"},
        {"id": "windows", "label": "本机 Windows OCR", "available": w_ok, "detail": w_why},
        {"id": "paddle", "label": "本机 PaddleOCR", "available": p_ok, "detail": p_why},
        {"id": "remote", "label": "远程 PaddleOCR-VL", "available": r_ok, "detail": r_why},
        {"id": "mineru", "label": "远程 MinerU（文档解析）", "available": m_ok, "detail": m_why},
        {"id": "none", "label": "关闭 OCR（只读文字层）", "available": True, "detail": "最快"},
    ]


def available() -> bool:
    return bool(_choose())


def backend_name() -> str:
    """当前生效后端：windows-ocr / paddleocr / none（报告与日志用）。"""
    return str(status().get("backend") or "none")
