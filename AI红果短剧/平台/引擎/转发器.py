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

用法：python3 转发器.py [监听端口] [目标端口]

目标端口省略/给 0 时自动探测 8930-8999 里真正活着的 Phosphene 面板
（面板每次启动从 8930 起找空口，不保证端口固定）。
"""
import os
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


def probe_panel(port, timeout=2.0):
    """探测 127.0.0.1:<port> 是不是 Phosphene 面板（/status 返回含 running 的 JSON）。"""
    import json as _json
    import urllib.request
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/status",
                                     headers={"Host": f"127.0.0.1:{port}"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = _json.loads(r.read().decode("utf-8", "replace"), strict=False)
        return isinstance(d, dict) and ("running" in d or "history" in d)
    except Exception:
        return False


def discover_target(default=8932, lo=8930, hi=8999):
    """面板不保证端口：App 启动时从 8930 扫到 8999 找空口。

    历史教训（2026-12-02）：plist 里写死 8931->8930，面板升级后漂到 8932，
    转发器每次连接都 RST 且不留任何日志，平台报错才发现。
    所以这里不再信任固定端口：先试给定值，不行就扫区间。
    """
    if probe_panel(default):
        return default
    for p in range(lo, hi + 1):
        if p == default:
            continue
        if probe_panel(p):
            print(f"[fwd] 面板不在 {default}，在 {p} 找到", flush=True)
            return p
    return 0


def handle(conn, target, target_port):
    try:
        up = socket.create_connection(target, 10)
    except Exception as e:
        # 静默失败是上次的根因：必须留痕，否则整条链路 100% RST 却没人知道。
        print(f"[fwd] upstream 127.0.0.1:{target_port} unreachable: {e}", flush=True)
        conn.close()
        return
    # 客户端→上游：需要重写 Host
    threading.Thread(target=pump, args=(conn, up, True, target_port), daemon=True).start()
    # 上游→客户端：原样回传
    pump(up, conn, False, target_port)


def main():
    listen_port = int(sys.argv[1]) if len(sys.argv) > 1 else 8932
    want = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", listen_port))
    srv.listen(64)
    target_port = want or discover_target()
    if not target_port:
        print("[fwd] 8930-8999 找不到面板，转发器退出", flush=True)
        sys.exit(2)
    print("forward %s:%d -> %s:%d (Host rewritten to 127.0.0.1:%d)"
          % ("0.0.0.0", listen_port, "127.0.0.1", target_port, target_port), flush=True)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handle, args=(conn, ("127.0.0.1", target_port),
                                              target_port), daemon=True).start()


if __name__ == "__main__":
    main()
