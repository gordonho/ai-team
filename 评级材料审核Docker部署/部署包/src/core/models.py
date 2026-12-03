# -*- coding: utf-8 -*-
"""数据模型：页面文本、证据、问题项。坐标统一为 PDF point（72dpi）坐标系。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

# OCR 常见字面混淆：数字间的破折号被识别成「一」，全角冒号、数字间空格等
_DASH_BETWEEN_DIGITS = re.compile(r"(?<=\d)\s*[一—–－~～]\s*(?=\d)")
_SPACE_BETWEEN_DIGITS = re.compile(r"(?<=\d)\s+(?=\d)")
_FULLWIDTH_COLON = re.compile(r"[：︓]")
# OCR 常把日期分隔符识别成全角句点/间隔号，并在两侧加空格：1954 ． 05 ． 06
_SEP_BETWEEN_DIGITS = re.compile(r"(?<=\d)\s*[．·。／/]\s*(?=\d)")

# 严重级别
BLOCKER = "blocker"   # 必改，否则材料不合格
WARN = "warn"         # 高风险，专家易扣分
INFO = "info"         # 提示，建议自查

SEVERITY_WEIGHT = {BLOCKER: 8.0, WARN: 2.0, INFO: 0.5}
SEVERITY_LABEL = {BLOCKER: "必改", WARN: "高风险", INFO: "提示"}

KIND_BASIC = "基本项"
KIND_OPTION = "选择项"
KIND_QUALITY = "数据质量"
KIND_UNKNOWN = "未识别分册"


@dataclass
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    # 该词区域「黑色墨迹」占比：真实文字有笔画（≈0.1—0.3），打码方块是均匀灰块
    # （≈0）。OCR 会把打码块读成汉字（「刘**」→「刘一」「许**」→「许到」），
    # 只有像素能区分。−1 表示未计算（PDF 文字层没有像素）。
    ink: float = -1.0

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x1, self.y1)


@dataclass
class Line:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    words: list[Word] = field(default_factory=list)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x1, self.y1)


@dataclass
class ImageBox:
    x0: float
    y0: float
    x1: float
    y1: float
    px_w: int = 0               # 图像原始像素宽（PDF 里的真实分辨率）
    px_h: int = 0               # 图像原始像素高

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x1, self.y1)


@dataclass
class Page:
    index: int                  # 1-based
    width: float
    height: float
    lines: list[Line] = field(default_factory=list)
    images: list[ImageBox] = field(default_factory=list)
    source: str = "text"        # text | ocr | empty
    ocr_ms: int = 0

    @property
    def text(self) -> str:
        return "\n".join(l.text for l in self.lines)

    @property
    def flat(self) -> str:
        """去掉所有空白，便于中文关键词匹配。"""
        return "".join(self.text.split())

    @property
    def char_count(self) -> int:
        return len(self.flat)

    @property
    def mflat(self) -> str:
        """用于正则匹配的归一化文本：修正 OCR 对日期/时间标点的误识别。"""
        t = _DASH_BETWEEN_DIGITS.sub("-", self.flat)
        t = _SEP_BETWEEN_DIGITS.sub("-", t)
        t = _SPACE_BETWEEN_DIGITS.sub("", t)
        t = _FULLWIDTH_COLON.sub(":", t)
        return t

    def find_lines(self, pattern) -> list[Line]:
        import re
        rx = re.compile(pattern) if isinstance(pattern, str) else pattern
        return [l for l in self.lines if rx.search(l.text)]


@dataclass
class Doc:
    name: str                    # 文件名
    path: str
    kind: str = KIND_UNKNOWN
    pages: list[Page] = field(default_factory=list)
    toc: list[tuple[int, str, int]] = field(default_factory=list)  # (level, title, page)
    page_count: int = 0
    hospital_hint: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def flat(self) -> str:
        return "".join(p.flat for p in self.pages)

    def page(self, n: int) -> Optional[Page]:
        if 1 <= n <= len(self.pages):
            return self.pages[n - 1]
        return None

    @property
    def ocr_pages(self) -> int:
        """走过 OCR 的页数（含“文字层 + 截图 OCR 叠加”的页）。"""
        return sum(1 for p in self.pages if p.source in ("ocr", "text+ocr"))

    @property
    def ocr_only_pages(self) -> int:
        """纯 OCR 页（无文字层，整页靠识别）。"""
        return sum(1 for p in self.pages if p.source == "ocr")


@dataclass
class Evidence:
    """证据锚点：定位到哪个文件、哪一页、哪个区域。"""
    doc: str
    page: int
    bbox: Optional[tuple[float, float, float, float]] = None
    snippet: str = ""
    note: str = ""

    def to_dict(self) -> dict:
        return {"doc": self.doc, "page": self.page,
                "bbox": list(self.bbox) if self.bbox else None,
                "snippet": self.snippet, "note": self.note}


@dataclass
class Finding:
    code: str            # 规则编号，如 C4
    title: str           # 规则名
    severity: str
    message: str         # 一句话结论
    advice: str = ""     # 整改建议
    evidence: list[Evidence] = field(default_factory=list)
    count: int = 1
    clause: str = ""     # 关联条款号
    source: str = "rule"  # rule | ai —— AI 结论只作提示，不参与评分
    confidence: float = 1.0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["severity_label"] = SEVERITY_LABEL.get(self.severity, self.severity)
        d["evidence"] = [e.to_dict() for e in self.evidence]
        d["source"] = self.source
        return d


@dataclass
class AuditResult:
    job_id: str
    files: list[dict] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    started_at: str = ""
    finished_at: str = ""
    elapsed_ms: int = 0

    @classmethod
    def from_payload(cls, data: dict) -> "AuditResult":
        """从落盘的 result.json 还原。

        必须原样带回 source / confidence / clause —— 漏掉 source 会让 AI 提示
        退化成规则结论并被计入评分（实测同一份材料报告里 19.7 分被算成 0 分）。
        """
        res = cls(job_id=data.get("job_id", ""), files=data.get("files", []) or [],
                  stats=data.get("stats", {}) or {},
                  started_at=data.get("started_at", ""),
                  finished_at=data.get("finished_at", ""),
                  elapsed_ms=int(data.get("elapsed_ms") or 0))
        for f in data.get("findings", []) or []:
            res.findings.append(Finding(
                code=f.get("code", ""), title=f.get("title", ""),
                severity=f.get("severity", INFO), message=f.get("message", ""),
                advice=f.get("advice", ""),
                evidence=[Evidence(**e) for e in (f.get("evidence") or [])],
                count=f.get("count", 1), clause=f.get("clause", ""),
                source=f.get("source", "rule"),
                confidence=f.get("confidence", 1.0)))
        return res

    def score(self) -> float:
        """评分只由规则层决定。

        AI 结论不进评分——模型有不确定性，若让它影响分数，同一份材料
        两次审核可能得到不同等级，报告的权威性就没了。AI 只作提示。
        """
        penalty = 0.0
        for f in self.findings:
            if f.source == "ai":
                continue
            penalty += SEVERITY_WEIGHT.get(f.severity, 0) * min(f.count, 6) ** 0.5
        return max(0.0, round(100.0 - penalty, 1))

    def grade(self) -> str:
        s = self.score()
        if s >= 90:
            return "可直接提交"
        if s >= 75:
            return "小修后可提交"
        if s >= 60:
            return "需整改"
        return "高风险，不建议提交"

    def summary(self) -> dict:
        c = {BLOCKER: 0, WARN: 0, INFO: 0}
        for f in self.findings:
            if f.source == "ai":
                continue
            c[f.severity] = c.get(f.severity, 0) + 1
        ai = [f for f in self.findings if f.source == "ai"]
        ai_c = {BLOCKER: 0, WARN: 0, INFO: 0}
        for f in ai:
            ai_c[f.severity] = ai_c.get(f.severity, 0) + 1
        return {
            "score": self.score(),
            "grade": self.grade(),
            "blocker": c[BLOCKER],
            "warn": c[WARN],
            "info": c[INFO],
            "total": sum(c.values()),
            "ai_total": len(ai),
            "ai_warn": ai_c[WARN],
            "ai_info": ai_c[INFO],
        }
