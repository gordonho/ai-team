# -*- coding: utf-8 -*-
"""远程 PaddleOCR-VL 后端与页面切换的回归。

不碰真实网络与真实 rules/ocr.yaml：配置路径临时指向 tmp，
HTTP 部分只测「回复解析」，避免 CI 依赖内网 GPUStack。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import ocr  # noqa: E402


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def t_parse_table_tags():
    raw = "<fcel>姓名：<fcel>张三<nl><fcel>性别：<fcel>男<nl><fcel>病案号：<fcel>A2026001"
    rows = ocr.vl_text(raw)
    check(len(rows) == 3, f"应得 3 行，实际 {rows}")
    check("姓名：张三" in rows[0], rows[0])
    # 中文与 ASCII 之间保留一个空格是 _clean 的既有行为（规则正则用 \s* 兼容）
    check("病案号" in rows[2] and "A2026001" in rows[2], rows[2])
    print("  ok 表格标记 <fcel>/<nl> → 按行 + 中文去空格")


def t_collapse_repeats():
    raw = "患者列表 | 性别 | 性别 | 性别 | 性别 | 性别 | 性别 | 性别 | 性别"
    rows = ocr.vl_text(raw)
    check(rows and rows[0].count("性别") <= 2, f"退化重复没折叠：{rows}")
    print("  ok 退化重复（| 性别 | 性别 …）被折叠")


def t_drop_noise():
    raw = " |  |  | \n—— —— ——\n正常一行\n正常一行\n"
    rows = ocr.vl_text(raw)
    check(rows == ["正常一行"], f"噪声行/重复行未清理：{rows}")
    print("  ok 空行、分隔行、重复行被丢弃")


def t_cfg_roundtrip_and_requested():
    old = ocr.OCR_YAML
    fd, tmp = tempfile.mkstemp(suffix=".yaml")
    os.close(fd)
    try:
        ocr.OCR_YAML = tmp
        ocr.save_cfg({"backend": "remote",
                      "remote": {"base_url": "http://127.0.0.1:9/v1", "model": "PaddleOCR-VL-0.9B"}})
        cfg = ocr.load_cfg()
        check(cfg["backend"] == "remote", cfg)
        check(cfg["remote"]["model"] == "PaddleOCR-VL-0.9B", cfg)
        os.environ.pop("ZSAUDIT_OCR_BACKEND", None)
        check(ocr._requested() == "remote", "配置里的 backend 没生效")
        os.environ["ZSAUDIT_OCR_BACKEND"] = "windows"
        check(ocr._requested() == "windows", "环境变量应优先于配置文件")
        os.environ.pop("ZSAUDIT_OCR_BACKEND", None)
        # 别名归一
        check(ocr._BACKEND_ALIAS.get("paddleocr-vl") == "remote", "别名未归一")
        print("  ok 配置读写 + 环境变量优先级 + 别名")
    finally:
        ocr.OCR_YAML = old
        try:
            os.remove(tmp)
        except OSError:
            pass


def t_remote_conf_inherits_ai():
    """remote 不填 base_url/api_key 时应复用 ai.yaml；ai.yaml 本就留空时则保持空。"""
    import yaml
    ai = {}
    try:
        ai = yaml.safe_load(open(ocr.AI_YAML, encoding="utf-8")) or {}
    except Exception:
        pass
    c = ocr._remote_conf()
    if (ai.get("base_url") or "").strip():
        check(bool(c["base_url"]), "未继承 ai.yaml 的 base_url")
        check(bool(c["api_key"]), "未继承 ai.yaml 的 api_key")
    else:
        check(c["base_url"] == "", "ai.yaml 未配置时不应凭空生出地址")
    check(c["model"] == "PaddleOCR-VL-0.9B", c["model"])
    print("  ok 远程参数回落到 rules/ai.yaml（无配置时安全留空）")


if __name__ == "__main__":
    for fn in (t_parse_table_tags, t_collapse_repeats, t_drop_noise,
               t_cfg_roundtrip_and_requested, t_remote_conf_inherits_ai):
        fn()
    print("全部通过：远程 OCR 解析 + 后端切换。")
