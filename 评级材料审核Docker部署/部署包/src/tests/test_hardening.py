# -*- coding: utf-8 -*-
"""单机版接口加固的回归用例（不起服务，直接测纯函数）。

锁住的是：上传文件名不得带出目录、文件名保留中文但去掉危险字符。
（原实现直接拼 `../../../x.pdf`，实测能把文件写到 data/ 之外。）
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as webapp


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print(f"  ok  {msg}")


def main() -> None:
    print("[文件名] 目录部分必须被剥掉")
    UPLOADS = os.path.abspath(webapp.UPLOADS)
    for raw in ("../../../evil.pdf", "..\\..\\..\\evil.pdf",
                "/etc/passwd.pdf", "C:\\Windows\\evil.pdf", "a/b/c.pdf"):
        name = webapp._safe_name(raw)
        dst = os.path.abspath(os.path.join(UPLOADS, f"deadbeef_{name}"))
        check(dst.startswith(UPLOADS + os.sep), f"{raw!r} → {name!r} 仍落在 uploads 内")
        check(".." not in name and "/" not in name and "\\" not in name,
              f"{raw!r} → {name!r} 不含路径片段")

    print("[文件名] 中文与正常后缀保留")
    check(webapp._safe_name("某市第一人民医院_选择项.pdf") == "某市第一人民医院_选择项.pdf",
          "中文文件名不应被改动")
    check(webapp._safe_name("a.pdf").endswith(".pdf"), "普通文件名保留原样")

    print("[文件名] 空名/怪字符/超长有兜底")
    check(webapp._safe_name("") == "upload.pdf", "空文件名要有兜底名")
    check(webapp._safe_name("..") == "upload.pdf", "纯 .. 要有兜底名")
    bad = webapp._safe_name('a<b>c:"|?*.pdf')
    check(not any(c in bad for c in '<>:"|?*'), f"危险字符应被替换，实际 {bad!r}")
    check(len(webapp._safe_name("x" * 400 + ".pdf")) <= 120, "文件名要截断，避免超长路径")

    print("[主机名] 只允许本机 Host（防 DNS rebinding）")
    hosts = webapp._ALLOWED_HOSTS
    check("127.0.0.1" in hosts and "localhost" in hosts, f"允许列表应含本机，实际 {hosts}")
    check("*" not in hosts, "不得放开成通配")

    print("\n全部通过：上传路径已收口到 uploads，Host 头已限定本机。")


if __name__ == "__main__":
    main()
