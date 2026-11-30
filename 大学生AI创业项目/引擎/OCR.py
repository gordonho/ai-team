# -*- coding: utf-8 -*-
"""图片 → 文字。三个后端，都本地跑，单据不出机器。

后端一 Vision（macOS 原生）：本机实测最好，0.4 秒/张，中文无额外依赖。
后端二 rapidocr（onnxruntime）：跨平台，Windows/Linux 演示机和容器里用这个。
后端三 tesseract：最后兜底。实测中文只能读出表格外四行键值，表体整块丢失，
              演示机上装了中文包也没用，不要指望它读表。

选哪家由 有Vision() → 有Rapid() → 有Tesseract() 的顺序自动决定，
容器里没有 Vision 自然落到 rapidocr。

这个模块只负责「把图上的字读出来」，不猜结构。读出来的行交给 分段 或人看。
"""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def 有Vision():
    try:
        import Vision, Quartz  # noqa
        return True
    except Exception:
        return False


def 有Tesseract():
    return shutil.which("tesseract") is not None


def _行合并(框们, 容差=12):
    """把带坐标的文本块按 y 归成行，行内按 x 排序。OCR 天然打散，不合并就没法与表格对齐。"""
    if not 框们:
        return []
    框们 = sorted(框们, key=lambda t: (t[1], t[0]))
    行 = []
    for 文本, x, y in 框们:
        if 行 and abs(y - 行[-1]["y"]) <= 容差:
            行[-1]["块"].append((x, 文本))
        else:
            行.append({"y": y, "块": [(x, 文本)]})
    return [[t for _, t in sorted(r["块"])] for r in 行]


def 识别Vision(路径: str):
    """macOS Vision。返回 [(文本, x, y)]。"""
    import Vision
    import Quartz
    from Foundation import NSURL

    url = NSURL.fileURLWithPath_(str(Path(路径).resolve()))
    源 = Quartz.CGImageSourceCreateWithURL(url, None)
    图 = Quartz.CGImageSourceCreateImageAtIndex(源, 0, None)
    句柄 = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(图, None)
    请求 = Vision.VNRecognizeTextRequest.alloc().init()
    # 坑：Vision 的 accurate 档（RecognitionLevel=1）不支持中文，
    # 只支持 en/fr/it/de/es/pt 六种。中文必须走 fast 档（=0）。
    # 设成 accurate 不会报错，只会返回空结果——看起来像「图太糊」，
    # 实际是语言不支持。这个坑排查了 20 分钟。
    级 = 0
    try:
        语言 = list(Vision.VNRecognizeTextRequest
                   .supportedRecognitionLanguagesForTextRecognitionLevel_revision_error_(1, 3, None)[0])
        if "zh-Hans" in 语言:
            级 = 1
    except Exception:
        pass
    请求.setRecognitionLevel_(级)
    请求.setRecognitionLanguages_(["zh-Hans", "zh-Hant", "en-US"])
    请求.setUsesLanguageCorrection_(True)
    ok, err = 句柄.performRequests_error_([请求], None)
    if not ok:
        raise RuntimeError(f"Vision 识别失败: {err}")
    出 = []
    for 观 in 请求.results() or []:
        候选 = 观.topCandidates_(1)
        if not 候选 or len(候选) == 0:
            continue
        文本 = 候选[0].string()
        框 = 观.boundingBox()
        # Vision 原点在左下，转成左上坐标便于按阅读顺序排
        x = float(框.origin.x) * 10000
        y = (1.0 - float(框.origin.y)) * 10000
        出.append((str(文本), x, y))
    return 出


def 有Rapid():
    try:
        import rapidocr_onnxruntime  # noqa
        return True
    except Exception:
        return False


def 识别Rapid(路径: str):
    """rapidocr 返回 [[框, 文本, 置信度], ...]。框是四点多边形。"""
    from rapidocr_onnxruntime import RapidOCR
    global _RAPID
    try:
        _RAPID
    except NameError:
        _RAPID = RapidOCR()
    结果, _ = _RAPID(路径)
    块们 = []
    for 框, 文, 分 in (结果 or []):
        xs = [p[0] for p in 框]
        ys = [p[1] for p in 框]
        # 统一成 (文本, x, y)：下游 _行合并 和 OCR到表格 都按这个三元组走
        块们.append((文, min(xs), min(ys)))
    return 块们


def 识别Tesseract(路径: str, 语言="chi_sim+eng"):
    """tesseract TSV 输出，取坐标。"""
    fd, out = tempfile.mkstemp(suffix=".tsv")
    import os
    os.close(fd)
    try:
        r = subprocess.run(
            ["tesseract", 路径, out[:-4], "-l", 语言, "--psm", "6", "tsv"],
            capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or "").strip()[:300])
        出 = []
        with open(out[:-4] + ".tsv", encoding="utf-8") as f:
            for i, line in enumerate(f):
                if i == 0:
                    continue
                列 = line.rstrip("\n").split("\t")
                if len(列) < 12:
                    continue
                if 列[11].strip() in ("", "-1"):
                    continue
                出.append((列[11], float(列[6]), float(列[7])))
        return 出
    finally:
        for p in (out, out[:-4] + ".tsv"):
            try:
                os.unlink(p)
            except OSError:
                pass


def 识别(路径: str, 后端=None):
    """返回 {"后端", "行", "块", "告警"}。行 = 按 y 合并后的二维文本。"""
    后缀 = Path(路径).suffix.lower()
    if 后缀 == ".pdf":
        raise RuntimeError("PDF 需先转图（sips / pdftoppm），本版未接")
    if 后端 is None:
        后端 = os.environ.get("OCR_BACKEND") or None
    if 后端 is None:
        if 有Vision():
            后端 = "vision"
        elif 有Rapid():
            后端 = "rapidocr"
        elif 有Tesseract():
            后端 = "tesseract"
        else:
            后端 = None
    if 后端 is None:
        raise RuntimeError("本机没有可用 OCR 后端")
    if 后端 == "vision":
        if not 有Vision():
            raise RuntimeError("Vision 不可用（仅 macOS 且需 pyobjc-framework-Vision）")
        块 = 识别Vision(路径)
    elif 后端 == "rapidocr":
        if not 有Rapid():
            raise RuntimeError("rapidocr 未安装（pip install rapidocr_onnxruntime）")
        块 = 识别Rapid(路径)
    else:
        if not 有Tesseract():
            raise RuntimeError("tesseract 未安装")
        块 = 识别Tesseract(路径)
    行 = _行合并(块)
    告警 = []
    if len(行) < 5:
        告警.append(f"只读到 {len(行)} 行文字，图可能太糊或不是表单")
    return {"后端": 后端, "行": 行, "块": 块, "告警": 告警}


if __name__ == "__main__":
    import sys, json
    r = 识别(sys.argv[1])
    print(f"后端 {r['后端']}，{len(r['行'])} 行，{len(r['块'])} 个文本块")
    for g in r["告警"]:
        print("  ·", g)
    for i, l in enumerate(r["行"][:30]):
        print(f"{i:3d}", " | ".join(l))
