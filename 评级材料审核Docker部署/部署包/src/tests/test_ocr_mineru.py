# -*- coding: utf-8 -*-
"""MinerU（文档解析服务）后端的回归。

不依赖内网服务与真实 rules/ocr.yaml：只测「返回解析 + 配置读写 + 坐标换算」，
网络探活/任务轮询留给人手验收（页面「保存并测试」会真跑一遍）。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import ocr  # noqa: E402


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def t_html_table_rows():
    html = ("<table><tr><td colspan=2>标本列表</td></tr>"
            "<tr><td>姓名</td><td>张三</td><td>性别</td><td>男</td></tr>"
            "<tr><td><img src='x.jpg'/></td><td>2</td></tr></table>")
    rows = ocr._html_table_rows(html)
    check(len(rows) == 3, f"应得 3 行，实际 {rows}")
    check(rows[1][:2] == ["姓名", "张三"], rows[1])
    check(rows[1][2:] == ["性别", "男"], rows[1])
    check(rows[2][0] == "" and rows[2][1] == "2", f"<img> 应被丢掉：{rows[2]}")
    print("  ok 表格 HTML → 行×单元格（空单元格、<img> 处理）")


def t_split_words():
    txt = "姓名张三"
    words = ocr._split_words(txt, (0.0, 0.0, 400.0, 20.0))
    check([w.text for w in words] == list(txt), words)
    check(abs(words[0].x0) < 1e-6, words[0])
    check(abs(words[-1].x1 - 400.0) < 1e-6, words[-1])
    xs = [w.x0 for w in words]
    check(xs == sorted(xs), f"字框没按阅读序递增：{xs}")
    # 空格不产出词框，但占宽度
    mixed = ocr._split_words("A1 张", (0.0, 0.0, 100.0, 10.0))
    check([w.text for w in mixed] == ["A1", "张"], mixed)
    check(mixed[1].x0 > mixed[0].x1, "空格应占位")
    print("  ok 行级 bbox → 逐字/逐词框（顺序、边界、空格占位）")


def t_mineru_lines():
    mj = {"pages": [{"page_idx": 0, "blocks": [
        {"type": "paragraph_title", "bbox": [0.1, 0.1, 0.5, 0.15],
         "content": [{"type": "text", "content": "1.1 病房医嘱处理"}]},
        {"type": "table", "bbox": [0.1, 0.2, 0.9, 0.4], "content": [
            {"type": "table_body", "content": "<table><tr><td>姓名</td><td>杨冬英</td></tr>"
                                              "<tr><td>性别</td><td>女</td></tr></table>"}]},
    ]}]}
    lines = ocr._mineru_lines(mj, 1000, 500)
    texts = [l.text for l in lines]
    check(any("1.1" in t for t in texts), texts)
    name = [l for l in lines if "杨冬英" in l.text]
    check(len(name) == 1, texts)
    ln = name[0]
    # 归一化坐标 → 像素：表格 y 0.2—0.4（500 高 → 100—200），两行各占 50；
    # 「姓名/杨冬英」是第 1 行 → y 100—150；x 0.1—0.9（1000 宽 → 100—900）
    check(abs(ln.x0 - 100) < 0.01 and abs(ln.x1 - 900) < 0.01, ln.bbox)
    check(abs(ln.y0 - 100) < 0.01 and abs(ln.y1 - 150) < 0.01, ln.bbox)
    check(ln.words and abs(ln.words[-1].x1 - 900) < 0.5, ln.words[-1].bbox if ln.words else None)
    print("  ok middle_json → Line（表格按行拆分 + 归一化坐标换算）")


def t_markdown_fallback():
    mj = {"pages": [{"page_idx": 0, "blocks": []}]}
    lines = ocr._mineru_lines(mj, 800, 400, "# 标题\n\n![](images/a.jpg)\n正文一行")
    texts = [l.text for l in lines]
    check(texts == ["标题", "正文一行"], texts)
    check(lines[0].y0 == 0 and abs(lines[1].y1 - 400) < 1e-6, [(l.y0, l.y1) for l in lines])
    print("  ok 无 blocks 时按 markdown 行做纵向条带兜底")


def t_cfg_roundtrip():
    old = ocr.OCR_YAML
    fd, tmp = tempfile.mkstemp(suffix=".yaml")
    os.close(fd)
    saved_env = os.environ.pop("ZSAUDIT_MINERU_URL", None)
    try:
        ocr.OCR_YAML = tmp
        ocr.save_cfg({"backend": "mineru", "mineru": {
            "base_url": "http://10.0.0.5:8000", "tier": "standard", "concurrency": 3}})
        cfg = ocr.load_cfg()
        check(cfg["backend"] == "mineru", cfg["backend"])
        check(cfg["mineru"]["tier"] == "standard", cfg["mineru"])
        check(cfg["mineru"]["concurrency"] == 3, cfg["mineru"])
        check(cfg["remote"]["model"] == "PaddleOCR-VL-0.9B", "写 mineru 不该冲掉 remote 段")
        c = ocr._mineru_conf()
        check(c["base_url"] == "http://10.0.0.5:8000", c)
        # 地址留空 → 内置默认地址；环境变量优先
        ocr.save_cfg({"mineru": {"base_url": "http://10.0.0.5:8000"}})
        os.environ["ZSAUDIT_MINERU_URL"] = "http://10.0.0.6:8000"
        check(ocr._mineru_conf()["base_url"] == "http://10.0.0.5:8000",
              "配置里的地址应优先于环境变量")
        ocr.OCR_YAML = os.path.join(tempfile.gettempdir(), "nope_mineru.yaml")
        check(ocr._mineru_conf()["base_url"] == "http://10.0.0.6:8000", "环境变量兜底失效")
        # 非法档位/并发收敛到可用范围
        bad = ocr._mineru_conf()
        check(bad["tier"] in ("flash", "basic", "standard", "advanced"), bad["tier"])
        check(1 <= bad["concurrency"] <= 4, bad["concurrency"])
        check(ocr._BACKEND_ALIAS.get("docvortex") == "mineru", "别名未归一")
        print("  ok 配置读写（mineru 段独立）+ 地址优先级 + 档位收敛")
    finally:
        ocr.OCR_YAML = old
        if saved_env is not None:
            os.environ["ZSAUDIT_MINERU_URL"] = saved_env
        else:
            os.environ.pop("ZSAUDIT_MINERU_URL", None)
        try:
            os.remove(tmp)
        except OSError:
            pass


def t_options_contains_mineru():
    opts = {o["id"]: o for o in ocr.options()}
    check("mineru" in opts, list(opts))
    check(isinstance(opts["mineru"]["available"], bool), opts["mineru"])
    print("  ok 下拉选项含 mineru（可用性由探活决定，不联网也不报错）")


if __name__ == "__main__":
    for fn in (t_html_table_rows, t_split_words, t_mineru_lines,
               t_markdown_fallback, t_cfg_roundtrip, t_options_contains_mineru):
        fn()
    print("全部通过：MinerU 结果解析 + 配置切换。")
