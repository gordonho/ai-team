#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TCP 转发：宿主机 0.0.0.0:8932 → 127.0.0.1:8931（Phosphene），并重写 Host 头。

为什么需要
----------
Docker 容器要访问宿主机的 Phosphene 面板，但有两道门：
  1. Phosphene 只 LISTEN 在 127.0.0.1:8931 —— 容器网络到不了
  2. Phosphene 的 _is_local_request() 校验 **Host 头必须是 loopback**
     （防 DNS rebinding / CSRF，见 mlx_ltx_panel.py:55807）
     容器发来的是 `host.docker.internal:8932` → 403 non-local request rejected

所以转发必须同时做两件事：转发字节 + 把 Host 头改写成 127.0.0.1:8931。
只做转发仍会 403 —— 这一点是实测出来的，不是推断。

注意：Host 头只在 HTTP 请求的第一行出现。改写方式是逐字节扫描，
碰到 "\r\nHost:" 就替换整行；其余字节原样透传（GET/POST 的 body 不动，
避免破坏 multipart 的二进制内容）。

用法：python3 fwd.py [监听端口] [目标端口]
"""
import socket
import sys
import threading


def rewrite_host(head: bytes, target_port: int) -> bytes:
    """把第一行之后的 Host 头改成 127.0.0.1:<target_port>。"""
    new = b"Host: 127.0.0.1:%d" % target_port
    out = []
    lines = head.split(b"\r\n")
    for i, ln in enumerate(lines):
        if i == 0:
            out.append(ln)
            continue
        low = ln.lower()
        if low.startswith(b"host:"):
            out.append(new)
        else:
            out.append(ln)
    return b"\r\n".join(out)


def pump(src, dst, rewrite_first: bool, target_port: int):
    first = True
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            if rewrite_first and first:
                first = False
                # 找第一个 \r\n\r\n 之前（含）的头部
                idx = data.find(b"\r\n\r\n")
                if idx > 0:
                    head = data[:idx]
                    rest = data[idx:]
                    data = rewrite_host(head, target_port) + rest
                else:
                    # 头部跨包，等下一段
                    head = b""
                    while b"\r\n\r\n" not in (head + data):
                        more = src.recv(65536)
                        if not more:
                            break
                        head += more
                    if b"\r\n\r\n" in head:
                        sep = head.find(b"\r\n\r\n")
                        data = rewrite_host(head[:sep], target_port) + head[sep + 4:]
                    else:
                        data = head + data
            dst.sendall(data)
    except Exception:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass


def handle(conn, target, target_port):
    try:
        up = socket.create_connection(target, 10)
    except Exception:
        conn.close()
        return
    # 客户端→上游：需要重写 Host
    threading.Thread(target=pump, args=(conn, up, True, target_port), daemon=True).start()
    # 上游→客户端：原样回传
    pump(up, conn, False, target_port)


def main():
    listen_port = int(sys.argv[1]) if len(sys.argv) > 1 else 8932
    target_port = int(sys.argv[2]) if len(sys.argv) > 2 else 8931
    listen = ("0.0.0.0", listen_port)
    target = ("127.0.0.1", target_port)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(listen)
    srv.listen(64)
    print("forward %s:%d -> %s:%d (Host rewritten to 127.0.0.1:%d)"
          % (listen[0], listen_port, target[0], target_port, target_port), flush=True)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handle, args=(conn, target, target_port), daemon=True).start()


if __name__ == "__main__":
    main()
