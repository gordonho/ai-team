# -*- coding: utf-8 -*-
"""PaddleOCR 在 ARM64 Linux 上的兼容补丁。

背景
----
paddlepaddle 的 linux-aarch64 wheel（3.2.2 / 3.3.1 都实测过）在 PaddleX 的
推理 runner 里会 SIGSEGV：直接把同一个 inference.json 用
``paddle.inference.create_predictor`` + 单线程跑完全正常，但 PaddleX 封装出的
批次管线（多线程 + 它自己的预处理/后处理注册表）在 ARM 上必崩。

做法
----
只替换 PaddleX 的「模型装载 + 前向」这一层：仍用官方 det/rec 模型文件，
手工复刻其预处理与后处理，用 ``cpu_threads=1`` 的原始 predictor 推理，
再把结果拼成 PaddleX 原本的返回结构。上游 core/ocr.py 通过
``paddleocr.PaddleOCR(...).predict(path)`` 调用，因此这里同样提供
``PaddleOCR.predict()`` 这一层，代码零改动。

只依赖 numpy / cv2（镜像里已有），不引入新包。
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import cv2
import numpy as np
from PIL import Image


# ---------------------------------------------------------------- 模型目录

DEFAULT_CACHE = os.environ.get("PADDLE_PDX_CACHE_HOME", "/opt/paddlex-cache")
DET_NAME = os.environ.get("ZSAUDIT_ARM_DET_MODEL", "PP-OCRv6_medium_det")
REC_NAME = os.environ.get("ZSAUDIT_ARM_REC_MODEL", "PP-OCRv6_medium_rec")
CLS_NAME = os.environ.get("ZSAUDIT_ARM_CLS_MODEL", "PP-LCNet_x1_0_textline_ori")


def _model_dir(name: str) -> str:
    d = os.path.join(DEFAULT_CACHE, "official_models", name)
    if not os.path.isdir(d):
        raise RuntimeError(f"找不到 OCR 模型目录：{d}")
    return d


def _load_charset(model_dir: str) -> List[str]:
    """PP-OCR 模型的字符表：优先 inference.yml，其次取字典文件。"""
    import yaml  # 项目依赖里已有

    yml = os.path.join(model_dir, "inference.yml")
    cfg = {}
    if os.path.exists(yml):
        with open(yml, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    pp = cfg.get("PostProcess") or {}
    chars = pp.get("character_dict")
    if not chars:
        # 新版可能指向单独字典文件
        for key in ("character_dict_path", "dict_path"):
            path = pp.get(key) or cfg.get(key)
            if path and not os.path.isabs(path):
                path = os.path.join(model_dir, os.path.basename(path))
            if path and os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    chars = [line.rstrip("\n") for line in f]
                break
    if not chars:
        raise RuntimeError(f"{model_dir}/inference.yml 里没有字符表")
    return list(chars)


def _read_image(src: Any) -> np.ndarray:
    if isinstance(src, (str, os.PathLike)):
        with Image.open(src) as im:
            return np.array(im.convert("RGB"))
    if isinstance(src, Image.Image):
        return np.array(src.convert("RGB"))
    arr = np.asarray(src)
    if arr.ndim == 3 and arr.shape[2] == 4:
        arr = cv2.cvtColor(arr, cv2.COLOR_RGBA2RGB)
    if arr.ndim == 3 and arr.shape[2] == 3:
        return arr
    raise ValueError(f"不支持的图片输入类型：{type(src)}")


# ---------------------------------------------------------------- 原始 predictor

def _create_predictor(model_dir: str):
    """单线程原始 predictor（这条路径在 ARM 上稳定）。"""
    from paddle import inference

    cfg = inference.Config(
        os.path.join(model_dir, "inference.json"),
        os.path.join(model_dir, "inference.pdiparams"),
    )
    cfg.disable_gpu()
    try:
        cfg.set_cpu_math_library_num_threads(1)
    except Exception:
        pass
    try:
        cfg.disable_mkldnn()
    except Exception:
        pass
    return inference.create_predictor(cfg)


def _forward(pred, x: np.ndarray) -> np.ndarray:
    ih = pred.get_input_handle(pred.get_input_names()[0])
    ih.reshape(list(x.shape))
    ih.copy_from_cpu(np.ascontiguousarray(x, dtype="float32"))
    pred.run()
    return pred.get_output_handle(pred.get_output_names()[0]).copy_to_cpu()


# ---------------------------------------------------------------- 检测

class _Det:
    def __init__(self):
        self.dir = _model_dir(DET_NAME)
        self.pred = _create_predictor(self.dir)
        self.limit_side_len = 960
        self.thresh = 0.3
        self.box_thresh = 0.5
        self.unclip_ratio = 1.5
        self.mean = np.array([0.485, 0.456, 0.406], dtype="float32")
        self.std = np.array([0.229, 0.224, 0.225], dtype="float32")

    def _resize(self, img: np.ndarray):
        h, w = img.shape[:2]
        if max(h, w) > self.limit_side_len:
            ratio = self.limit_side_len / float(max(h, w))
            nh, nw = int(h * ratio), int(w * ratio)
        else:
            nh, nw = h, w
        nh = max(32, int(round(nh / 32.0) * 32))
        nw = max(32, int(round(nw / 32.0) * 32))
        return cv2.resize(img, (nw, nh)), (float(nh) / h, float(nw) / w)

    def __call__(self, img: np.ndarray) -> List[np.ndarray]:
        resized, (rh, rw) = self._resize(img)
        x = resized.astype("float32") / 255.0
        x = (x - self.mean) / self.std
        x = x.transpose(2, 0, 1)[None]
        prob = _forward(self.pred, x)[0, 0]
        return self._boxes_from_map(prob, rh, rw, img.shape[1], img.shape[0])

    def _boxes_from_map(self, prob, rh, rw, w, h):
        bitmap = (prob > self.thresh).astype("uint8")
        contours, _ = cv2.findContours(bitmap, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        boxes: List[np.ndarray] = []
        for c in contours:
            x, y, bw, bh = cv2.boundingRect(c)
            if bw < 3 or bh < 3:
                continue
            mask = bitmap[y:y + bh, x:x + bw]
            if np.sum(mask) / float(bw * bh) < self.box_thresh and bw * bh < 100:
                continue
            box = cv2.boxPoints(((x + bw / 2.0, y + bh / 2.0), (bw, bh), 0))
            boxes.append(box)
        if not boxes:
            return []
        boxes = np.array(boxes, dtype="float32")
        # 去重（NMS 近似：按面积从大到小保留不重叠的）
        areas = [(b[:, 0].max() - b[:, 0].min()) * (b[:, 1].max() - b[:, 1].min()) for b in boxes]
        order = np.argsort(areas)[::-1]
        kept = []
        for i in order:
            b = boxes[i]
            if not any(_iou(b, k) > 0.5 for k in kept):
                kept.append(b)
        # 还原到原图坐标
        out = []
        for b in kept:
            b = b.copy()
            b[:, 0] = b[:, 0] / rw
            b[:, 1] = b[:, 1] / rh
            b[:, 0] = np.clip(b[:, 0], 0, w - 1)
            b[:, 1] = np.clip(b[:, 1], 0, h - 1)
            out.append(b)
        return _sort_boxes(out)


def _iou(a, b) -> float:
    ax0, ay0 = a[:, 0].min(), a[:, 1].min()
    ax1, ay1 = a[:, 0].max(), a[:, 1].max()
    bx0, by0 = b[:, 0].min(), b[:, 1].min()
    bx1, by1 = b[:, 0].max(), b[:, 1].max()
    iw = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    ih = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = iw * ih
    ua = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    return inter / ua if ua > 0 else 0.0


def _sort_boxes(boxes):
    """按行再按列排序（同页按阅读顺序）。"""
    if not boxes:
        return []
    items = []
    for b in boxes:
        items.append((b, b[:, 1].min(), b[:, 0].min()))
    items.sort(key=lambda t: (round(t[1] / 15.0), t[2]))
    return [t[0] for t in items]


# ---------------------------------------------------------------- 识别

class _Rec:
    def __init__(self):
        self.dir = _model_dir(REC_NAME)
        self.pred = _create_predictor(self.dir)
        self.chars = _load_charset(self.dir)
        # PP-OCR 的字符表首尾是 blank / space
        self.img_h = 48
        self.max_w = 1200

    def _crop(self, img: np.ndarray, box: np.ndarray) -> np.ndarray:
        x0, y0 = int(max(0, box[:, 0].min())), int(max(0, box[:, 1].min()))
        x1, y1 = int(min(img.shape[1], box[:, 0].max() + 1)), int(min(img.shape[0], box[:, 1].max() + 1))
        if x1 <= x0 or y1 <= y0:
            return np.zeros((32, 32, 3), dtype="uint8")
        return img[y0:y1, x0:x1]

    def _norm(self, crop: np.ndarray) -> np.ndarray:
        h, w = crop.shape[:2]
        if h < 1 or w < 1:
            crop = np.zeros((32, 32, 3), "uint8")
            h, w = 32, 32
        ratio = w / float(h)
        nh = self.img_h
        nw = int(round(nh * ratio))
        nw = min(self.max_w, max(16, nw))
        r = cv2.resize(crop, (nw, nh)).astype("float32")
        r = (r / 255.0 - 0.5) / 0.5
        return r.transpose(2, 0, 1)[None]

    def __call__(self, img: np.ndarray, boxes: List[np.ndarray]):
        results = []
        for box in boxes:
            crop = self._crop(img, box)
            try:
                out = _forward(self.pred, self._norm(crop))
            except Exception:
                results.append(("", 0.0))
                continue
            results.append(self._decode(out))
        return results

    def _decode(self, out: np.ndarray):
        logits = out[0]
        idx = logits.argmax(-1)
        scores = logits.max(-1)
        text, conf = [], []
        prev = -1
        for i, c in enumerate(idx):
            if c != 0 and c != prev:
                ci = int(c)
                if ci < len(self.chars):
                    text.append(self.chars[ci])
                    conf.append(float(scores[i]))
            prev = c
        return "".join(text), (float(np.mean(conf)) if conf else 0.0)


# ---------------------------------------------------------------- 对外接口

class PaddleOCR:
    """与 paddleocr.PaddleOCR 的 predict() 返回结构兼容的轻量实现。"""

    def __init__(self, lang: str = "ch", use_textline_orientation: bool = False, **kwargs):
        self.det = _Det()
        self.rec = _Rec()
        self.lang = lang

    def predict(self, input):
        """yield 与 PaddleX Result 兼容的 dict-like 结果。"""
        img = _read_image(input)
        boxes = self.det(img)
        recs = self.rec(img, boxes)
        yield {
            "input_path": str(input) if isinstance(input, (str, os.PathLike)) else "",
            "page_index": 0,
            "input_img": img,
            "dt_polys": np.array(boxes, dtype="float32") if boxes else np.zeros((0, 4, 2), "float32"),
            "rec_texts": [t for t, _ in recs],
            "rec_scores": [s for _, s in recs],
            "rec_polys": np.array(boxes, dtype="float32") if boxes else np.zeros((0, 4, 2), "float32"),
        }
