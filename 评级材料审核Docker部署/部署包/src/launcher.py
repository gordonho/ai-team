# -*- coding: utf-8 -*-
"""统一入口（源码运行 & PyInstaller 单文件 exe 共用）。

行为
----
- 双击 / 无参数运行 → 起本地 Web 服务，并自动打开浏览器；
- 带命令行参数运行 → 原样转给 cli.py（批处理用法不变）。

之所以单独一个入口，是因为打包后不能靠 app.py 的 __main__：
PyInstaller 需要一个明确的顶层脚本，且要在服务起来后打开浏览器。
"""
from __future__ import annotations

import multiprocessing
import os
import socket
import sys
import threading
import time
import webbrowser


def _free_port() -> int:
    """找一个空闲端口（默认 8765，被占则往后顺延）。"""
    for p in range(8765, 8800):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return 8765


def _open_browser(port: int, delay: float = 1.2) -> None:
    def run():
        time.sleep(delay)
        try:
            webbrowser.open(f"http://127.0.0.1:{port}/")
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()


def _cli_argv(argv):
    """打包后 `exe --files a.pdf` 里的参数：首个参数是 exe 路径，要保留成 prog。"""
    out = [argv[0]] + list(argv[1:])
    return out


def main() -> None:
    # PyInstaller 单文件 + 多进程保护（uvicorn/worker 里会用到）
    multiprocessing.freeze_support()

    # 打包运行时：把 multipart 上传的临时文件也落到 data/ 下，
    # 免得 300MB 的材料写进系统临时目录（C 盘）或被清理策略删掉。
    try:
        from core import paths as _paths

        os.environ.setdefault("TMPDIR", _paths.DATA)
        os.environ.setdefault("TEMP", _paths.DATA)
        os.environ.setdefault("TMP", _paths.DATA)
    except Exception:
        pass

    if len(sys.argv) > 1:
        from cli import main as cli_main

        sys.argv = _cli_argv(sys.argv)
        cli_main()
        return

    import uvicorn

    from app import app

    port = int(os.environ.get("PORT") or _free_port())
    host = os.environ.get("HOST", "127.0.0.1")
    url = f"http://127.0.0.1:{port}/"
    print("=" * 60)
    print("  评级材料自动审核 · 本地版")
    print(f"  地址：{url}")
    print("  关闭本窗口即停止服务（审核结果在 data/ 目录）")
    print("=" * 60)
    if os.environ.get("ZSAUDIT_NO_BROWSER") not in ("1", "true"):
        _open_browser(port)
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
