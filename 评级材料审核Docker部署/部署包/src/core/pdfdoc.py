# -*- coding: utf-8 -*-
"""PDF 解析：文本层 + 截图 OCR 双通道；提取书签、图像块、院名等信息。

OCR 触发的判据是「页内是否有大幅截图」，不是「文字层字数是否够」——
实测评审材料普遍有页眉页脚（医院名 + 材料名 + 页码，约 120 字），
按字数判断会让 334 页的截图册一页都不 OCR，截图里的日期、单号、病案号全部读不到。
"""
from __future__ import annotations

import os
import queue
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Optional

import pymupdf

from . import ocr as ocr_mod
from .models import (Doc, ImageBox, KIND_BASIC, KIND_OPTION, KIND_QUALITY,
                     KIND_UNKNOWN, Line, Page, Word)

MIN_TEXT_CHARS = 40          # 少于此字数且无大图时，仍尝试 OCR（纯图片页）
OCR_IMG_AREA_RATIO = 0.25    # 页内最大图占页面面积 ≥ 此比例 → 判定为“截图页”，必须 OCR
OCR_IMG_MIN_PX = 500         # 原生分辨率小于此值不 OCR（重采样后必然糊）
OCR_IMG_AREA_MIN = 0.06      # 页内「截图级」图块：面积占页 ≥6%（排除 logo、页眉横幅）
HOSPITAL_RE = re.compile(r"([\u4e00-\u9fa5]{2,18}(?:医院|卫生院|医疗中心|医学中心|保健院|门诊部|附属医院))")

_KIND_HINTS = [
    (KIND_QUALITY, ["数据质量", "数据质量项"]),
    (KIND_BASIC, ["基本项"]),
    (KIND_OPTION, ["选择项"]),
]


def _lines_from_dict(page_dict: dict) -> tuple[list[Line], list[ImageBox]]:
    lines: list[Line] = []
    images: list[ImageBox] = []
    for b in page_dict.get("blocks", []):
        if b.get("type") == 1:
            x0, y0, x1, y1 = b["bbox"]
            # width/height 是图像**原始像素**，与 bbox（显示尺寸，单位 point）无关。
            # 判定「打印是否糊」要看 像素 / 显示英寸；只显示尺寸小是另一回事。
            images.append(ImageBox(x0, y0, x1, y1,
                                   px_w=int(b.get("width") or 0),
                                   px_h=int(b.get("height") or 0)))
            continue
        for l in b.get("lines", []):
            spans = l.get("spans", [])
            if not spans:
                continue
            text = "".join(s.get("text", "") for s in spans).strip()
            if not text:
                continue
            x0, y0, x1, y1 = l["bbox"]
            words = []
            for s in spans:
                st = s.get("text", "")
                if not st.strip():
                    continue
                sx0, sy0, sx1, sy1 = s["bbox"]
                words.append(Word(st, sx0, sy0, sx1, sy1))
            lines.append(Line(text, x0, y0, x1, y1, words))
    return lines, images


def classify_kind(name: str, cover_text: str) -> str:
    hay = (name + "\n" + cover_text[:2000])
    for kind, keys in _KIND_HINTS:
        if any(k in hay for k in keys):
            return kind
    return KIND_UNKNOWN


def render_page(pdf_path: str, page_index: int, out_png: str, dpi: int = 110) -> str:
    with pymupdf.open(pdf_path) as doc:
        page = doc[page_index - 1]
        pix = page.get_pixmap(dpi=dpi)
        pix.save(out_png)
    return out_png


def _render_temp(pdf_path: str, page_index: int, out_png: str, dpi: int) -> str:
    with pymupdf.open(pdf_path) as doc:
        page = doc[page_index - 1]
        max_side = max(page.rect.width, page.rect.height)
        eff = dpi
        # 控制单页像素规模，避免超大画布拖慢 OCR
        if max_side * eff / 72.0 > 3200:
            eff = int(3200 * 72 / max_side)
        pix = page.get_pixmap(dpi=max(eff, 120))
        pix.save(out_png)
    return out_png


def _pick_images(page, min_area: float = OCR_IMG_AREA_MIN) -> list:
    """页内所有「截图级」图块，按面积从大到小。

    一页拼 3 张手机截图是评审材料的常见形态（实测某院基础项 52 页如此）。
    只取面积最大的那一张，另外两张的字就完全读不到——日期、单号、病案号都在
    那两张里，后面的 D 族一致性检查会因此判"材料缺失"。
    """
    try:
        infos = [i for i in page.get_image_info(xrefs=True) if i.get("bbox")]
    except Exception:
        return []
    pa = max(page.rect.width * page.rect.height, 1.0)
    out = []
    for i in infos:
        x0, y0, x1, y1 = i["bbox"]
        w, h = x1 - x0, y1 - y0
        if w <= 0 or h <= 0:
            continue
        if w * h / pa < min_area:
            continue
        out.append(i)
    out.sort(key=lambda i: -((i["bbox"][2] - i["bbox"][0]) * (i["bbox"][3] - i["bbox"][1])))
    return out


def _pick_image(page):
    """取页内面积最大的嵌入图（带 xref 与 bbox）。保留给旧调用方。"""
    infos = _pick_images(page, min_area=0.0)
    return infos[0] if infos else None


def _upscale_mode():
    """OCR 前是否放大：auto（按识别质量重试）| 0（关闭）| 2/3（固定倍数）。"""
    raw = (os.environ.get("ZSAUDIT_OCR_UPSCALE") or "auto").strip().lower()
    if raw in ("0", "off", "none", "false", "no"):
        return 0
    if raw in ("", "auto", "1", "on", "true", "yes"):
        return "auto"
    try:
        return max(1, min(4, int(raw)))
    except ValueError:
        return "auto"


def _pix_to_png(pix, out_png: str, scale: int = 1) -> None:
    if scale <= 1:
        pix.save(out_png)
        return
    from PIL import Image
    mode = {1: "L", 3: "RGB", 4: "RGBA"}.get(pix.n, "RGB")
    try:
        im = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
    except Exception:
        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if im.mode in ("RGBA", "LA"):
        bg = Image.new("RGB", im.size, "white")     # 透明底合成到白底，OCR 才不会丢字
        bg.paste(im, mask=im.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")
    im = im.resize((im.width * scale, im.height * scale), Image.LANCZOS)
    im.save(out_png)


def _ocr_one_image(pix, bbox, out_png: str, scale: int) -> Optional[tuple]:
    """识别一张图，返回 (lines, 耗时ms, 字符数)；坐标已折算回 PDF point。"""
    _pix_to_png(pix, out_png, scale)
    got = ocr_mod.ocr_png(out_png, dpi=72)      # 72 → scale=1，产出坐标即像素
    if not got:
        return None
    text, lines, ms = got
    if scale > 1:
        for ln in lines:
            for w in ln.words:
                w.x0, w.x1 = w.x0 / scale, w.x1 / scale
                w.y0, w.y1 = w.y0 / scale, w.y1 / scale
            ln.x0, ln.x1 = ln.x0 / scale, ln.x1 / scale
            ln.y0, ln.y1 = ln.y0 / scale, ln.y1 / scale
    bw = max(bbox[2] - bbox[0], 1.0)
    bh = max(bbox[3] - bbox[1], 1.0)
    sx, sy = bw / max(pix.width, 1), bh / max(pix.height, 1)
    for ln in lines:
        for w in ln.words:
            w.x0, w.x1 = bbox[0] + w.x0 * sx, bbox[0] + w.x1 * sx
            w.y0, w.y1 = bbox[1] + w.y0 * sy, bbox[1] + w.y1 * sy
        ln.x0, ln.x1 = bbox[0] + ln.x0 * sx, bbox[0] + ln.x1 * sx
        ln.y0, ln.y1 = bbox[1] + ln.y0 * sy, bbox[1] + ln.y1 * sy
    return lines, ms, len(text)


def _ocr_image_adaptive(pix, bbox, out_png: str) -> Optional[tuple]:
    """先按原始像素识别；结果太少时放大 2 倍重来一次，取字符更多的那次。

    实测（某院 810×1080 手机截图）：1x 出 7 行 74 字，2x 出 15 行 122 字；
    而 1920×1080 桌面截图 1x 已有 79 行，放大只多 6 行、耗时翻倍——
    所以不能无条件放大，得看第一次识别的结果够不够。
    """
    mode = _upscale_mode()
    if mode != "auto":
        scale = max(1, int(mode))
        got = _ocr_one_image(pix, bbox, out_png, scale)
        return (got + (scale,)) if got else None

    first = _ocr_one_image(pix, bbox, out_png, 1)
    if first is None:
        return None
    n_lines, chars = len(first[0]), first[2]
    if (n_lines >= 8 and chars >= 80) or max(pix.width, pix.height) * 2 > 3200:
        return first + (1,)
    second = _ocr_one_image(pix, bbox, out_png, 2)
    if second and second[2] > chars * 1.05:
        return second + (2,)
    return first + (1,)


def _ocr_page_image(pdf_path: str, page_index: int, out_png: str,
                    fallback_dpi: int = 200):
    """对页面内所有「截图级」图块按原始分辨率 OCR（每次独立打开 PDF，线程安全）。

    返回 (lines, 耗时ms, 说明)；坐标已折算回 PDF point。
    取不到嵌入图（矢量拼接的“截图”）时退化为整页渲染后识别。
    """
    all_lines: list = []
    ms = 0
    parts: list[str] = []
    try:
        with pymupdf.open(pdf_path) as doc:
            page = doc[page_index - 1]
            for info in _pick_images(page):
                xref = info.get("xref")
                if not xref:
                    continue
                try:
                    pix = pymupdf.Pixmap(doc, xref)
                    if pix.n - pix.alpha >= 4:
                        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                    if max(pix.width, pix.height) < OCR_IMG_MIN_PX:
                        continue
                except Exception:
                    continue
                got = _ocr_image_adaptive(pix, info["bbox"], out_png)
                if not got or not got[0]:
                    continue
                all_lines.extend(got[0])
                ms += got[1]
                parts.append(f"{pix.width}x{pix.height}" + (f"@{got[3]}x" if got[3] > 1 else ""))
    except Exception:
        return None

    if not all_lines:
        try:
            _render_temp(pdf_path, page_index, out_png, fallback_dpi)
            got = ocr_mod.ocr_png(out_png, dpi=max(120, fallback_dpi))
            if not got:
                return None
            _text, lines, ms2 = got
            return lines, ms2, "整页渲染"
        except Exception:
            return None

    all_lines.sort(key=lambda l: (round(l.y0 / 4.0), l.x0))
    return all_lines, ms, "、".join(parts)


_NOISE_RE = re.compile(r"[\s·•．.,，。:：;；|_\-—–~（）()\[\]【】]+")


def _norm(s: str) -> str:
    return _NOISE_RE.sub("", s or "")


def _merge_lines(text_lines, ocr_lines):
    """文本层 + 截图 OCR 合并去重。

    材料常见形态是「页眉页脚有文字层、正文截图没有」——两者互补，不能二选一。
    纯扫描件（两份内容相同）时 OCR 行会被判为重复而丢弃，避免同一段话算两遍。
    """
    base = _norm("".join(l.text for l in text_lines))
    keep = []
    for ln in ocr_lines:
        t = _norm(ln.text)
        if len(t) < 2:
            continue
        if t in base:
            continue
        if len(t) >= 6:
            grams = [t[i:i + 2] for i in range(len(t) - 1)]
            if grams and sum(1 for g in grams if g in base) / len(grams) >= 0.7:
                continue
        keep.append(ln)
        base += t
    keep.sort(key=lambda l: (round(l.y0 / 4.0), l.x0))
    return keep


def load_doc(path: str, cache_dir: str, ocr_dpi: int = 200,
             use_ocr: bool = True,
             progress: Optional[Callable[[int, int, str], None]] = None,
             ocr_area_ratio: float = OCR_IMG_AREA_RATIO,
             ocr_workers: int = 4,
             ocr_max_pages: int = 0) -> Doc:
    """解析单个 PDF。progress(已处理页, 总页, 说明)。

    两遍走：先顺序抽取文本层与图像块（快），再对「截图页」并行 OCR 并与文字层合并。
    """
    os.makedirs(cache_dir, exist_ok=True)
    doc = Doc(name=os.path.basename(path), path=path)
    with pymupdf.open(path) as pdf:
        doc.page_count = pdf.page_count
        try:
            doc.toc = [(lv, title, pg) for lv, title, pg in pdf.get_toc(simple=True)]
        except Exception:
            doc.toc = []
        doc.meta = dict(pdf.metadata or {})

        for i in range(pdf.page_count):
            page = pdf[i]
            lines, images = _lines_from_dict(page.get_text("dict"))
            p = Page(index=i + 1, width=page.rect.width, height=page.rect.height,
                     lines=lines, images=images,
                     source="text" if lines else "empty")
            doc.pages.append(p)
            if progress:
                progress(i + 1, pdf.page_count, f"{doc.name} 第 {i+1} 页（{p.source}）")

    # ---------------- 截图页 OCR（与文字层合并） ----------------
    cands = []
    if use_ocr:
        for p in doc.pages:
            if not p.images:
                if p.char_count < MIN_TEXT_CHARS:
                    cands.append(p.index)
                continue
            # 用「截图级图块面积合计」而不是「最大一张」：一页拼 3 张竖屏截图时，
            # 单张只占 16%，低于阈值就被跳过，整页的界面文字全丢。
            pa = max(p.width * p.height, 1.0)
            shots = [b for b in p.images
                     if b.width > 0 and b.height > 0 and b.width * b.height / pa >= OCR_IMG_AREA_MIN]
            ratio = sum(b.width * b.height for b in shots) / pa if shots else 0.0
            if ratio >= ocr_area_ratio or p.char_count < MIN_TEXT_CHARS:
                cands.append(p.index)
        if ocr_max_pages and len(cands) > ocr_max_pages:
            cands = cands[:ocr_max_pages]

    if cands:
        total = len(cands)
        done = [0]
        lock = threading.Lock()
        used = [0]
        nw = max(1, int(ocr_workers or 1))
        # 每个线程固定复用一个临时文件：几百页 OCR 若逐页新建+删除，既产生大量
        # 文件操作噪声，也容易撞上安全策略对批量删除的拦截。
        slots = queue.Queue()
        for i in range(nw):
            slots.put(i)

        def work(no: int):
            slot = slots.get()
            png = os.path.join(cache_dir, f".ocr_w{slot}.png")
            try:
                return no, _ocr_page_image(path, no, png, ocr_dpi)
            except BaseException:
                return no, None
            finally:
                try:
                    if os.path.exists(png):
                        os.remove(png)
                except BaseException:
                    pass
                slots.put(slot)

        with ThreadPoolExecutor(max_workers=nw) as ex:
            futs = [ex.submit(work, no) for no in cands]
            for fut in as_completed(futs):
                no, got = fut.result()
                if got and got[0]:
                    lines, _ms, _note = got
                    p = doc.pages[no - 1]
                    if p.lines:
                        merged = _merge_lines(p.lines, lines)
                        if merged:
                            p.lines = p.lines + merged
                        p.source = "text+ocr"
                    else:
                        p.lines = lines
                        p.source = "ocr"
                    used[0] += 1
                with lock:
                    done[0] += 1
                    if progress:
                        progress(done[0], total,
                                 f"{doc.name} OCR {done[0]}/{total} 页（已识别 {used[0]} 页）")

    cover = "".join(pg.flat for pg in doc.pages[:2])
    doc.kind = classify_kind(doc.name, cover)
    m = HOSPITAL_RE.search(cover)
    doc.hospital_hint = m.group(1) if m else ""
    return doc


def load_clause_library(path: str) -> list[dict]:
    """读取条款库。支持 xlsx / csv / txt（每条一行）。"""
    ext = os.path.splitext(path)[1].lower()
    rows: list[dict] = []
    if ext in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        data = list(ws.iter_rows(values_only=True))
        if not data:
            return []
        header = [str(c).strip() if c is not None else "" for c in data[0]]
        idx = {name: i for i, name in enumerate(header)}

        def pick(row, *names, default=""):
            for n in names:
                for k, i in idx.items():
                    if n in k:
                        v = row[i] if i < len(row) else None
                        if v not in (None, ""):
                            return str(v).strip()
            return default

        for row in data[1:]:
            if not row or all(c in (None, "") for c in row):
                continue
            code = pick(row, "条款号", "编号", "项目编号")
            name = pick(row, "条款名称", "项目名称", "名称", "内容")
            if not code and not name:
                continue
            rows.append({"clause": code, "name": name,
                         "volume": pick(row, "分册", "册", "类别"),
                         "level": pick(row, "级别", "等级"),
                         "required": pick(row, "必查", "必选", default="是")})
        return rows
    if ext in (".csv", ".txt"):
        import csv
        with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
            text = f.read()
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = re.split(r"[,\t;|]", line)
            rows.append({"clause": parts[0].strip(),
                         "name": parts[1].strip() if len(parts) > 1 else "",
                         "volume": parts[2].strip() if len(parts) > 2 else "",
                         "level": parts[3].strip() if len(parts) > 3 else "",
                         "required": "是"})
        return rows
    if ext == ".pdf":
        with pymupdf.open(path) as pdf:
            for i in range(pdf.page_count):
                for ln in pdf[i].get_text().splitlines():
                    ln = ln.strip()
                    m = re.match(r"^(\d+(?:\.\d+){1,3})[\s、.]+(.{2,60})$", ln)
                    if m:
                        rows.append({"clause": m.group(1), "name": m.group(2).strip(),
                                     "volume": "", "level": "", "required": "是"})
        return rows
    return []
