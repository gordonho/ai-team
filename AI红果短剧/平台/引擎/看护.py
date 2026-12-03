#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台看护：容器与引擎的定时体检 + 自愈。

为什么需要
----------
2026-12-02 实测：ai-team-platform-v2 容器 ExitCode=137 退出后，
**四个小时没人发现** —— restart:unless-stopped 只在 docker daemon 感知到
退出时拉起，内存吃紧（Docker 桌面虚拟内存只有 7.65GB，H3 渲染会顶满）
时 daemon 自己也会受影响，策略靠不住。

所以做两层：
1. 本脚本（launchd 定时，5 分钟一次）主动检查，发现不在就拉起
2. 检查结果写进一个 JSON 状态文件，平台界面直接读 —— 「服务健康」页有数据可看

检查项
------
- Docker 容器：ai-team-mysql / ai-team-platform / ai-team-platform-v2
- 引擎端口：Phosphene 转发口、ComfyUI 转发口
- 引擎接口：Phosphene /status、ComfyUI /system_stats（能连上才算真活着）

**只做加法**：拉起容器、记录状态。不删数据、不改配置、不动网络。
"""
import json
import os
import subprocess
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATE = os.path.join(ROOT, "平台", "引擎", "看护状态.json")
LOG = os.path.join(ROOT, "平台", "引擎", "看护.log")
COMPOSE = os.path.join(ROOT, "平台", "v2", "docker-compose.yml")

# 白名单：**只管活着的容器**。2026-12-02 ican 决定停用 8955 / v2 容器，
# 它是刻意停掉的退役服务，看护绝不能把它拉回来（当晚被误拉起 4 次）。
# 加新容器时只往这里加，不要按「所有容器」遍历。
CONTAINERS = ["ai-team-mysql", "ai-team-platform"]

# 明确不碰的容器：即使状态不是 running 也绝不 start。
NEVER_START = ["ai-team-platform-v2"]
PORTS = [("Phosphene", 8931), ("ComfyUI", 8189)]
ENGINES = [("Phosphene", "http://127.0.0.1:8931/status"),
           ("ComfyUI", "http://127.0.0.1:8189/system_stats")]


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    print(line)


def sh(*a):
    return subprocess.run(a, capture_output=True, text=True, timeout=90).stdout.strip()


def container_state(name):
    r = subprocess.run(["docker", "inspect", name, "--format",
                        "{{.State.Status}}|{{.State.ExitCode}}|{{.State.Health.Status}}"],
                       capture_output=True, text=True, timeout=30)
    out = (r.stdout or "").strip()
    if not out:
        return {"name": name, "exists": False}
    parts = (out.split("|") + ["", "", ""])[:3]
    return {"name": name, "exists": True, "status": parts[0],
            "exit_code": parts[1], "health": parts[2] or "n/a"}


def restart_container(name):
    """拉起容器。只 start，不删、不重建（不碰数据）。"""
    log(f"拉起容器 {name}")
    r = subprocess.run(["docker", "start", name], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        # 容器不存在或已损坏 → 用 compose 重建（不删卷）
        log(f"docker start 失败，改用 compose up：{(r.stderr or r.stdout).strip()[:150]}")
        subprocess.run(["docker", "compose", "-f", COMPOSE, "up", "-d"],
                       capture_output=True, text=True, timeout=280)
    return True


def port_alive(port):
    r = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"],
                       capture_output=True, text=True, timeout=20)
    return bool((r.stdout or "").strip())


def engine_alive(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status == 200
    except Exception:
        return False


COMFY_HOME = "/Volumes/SSD-HFS/ComfyUI/ComfyUI"
COMFY_PY = os.path.join(COMFY_HOME, ".venv", "bin", "python")


def comfy_running():
    """ComfyUI 本体在不在（8188 有人监听）。"""
    r = subprocess.run(["lsof", "-nP", "-iTCP:8188", "-sTCP:LISTEN"],
                       capture_output=True, text=True, timeout=20)
    return bool((r.stdout or "").strip())


def start_comfy():
    """拉起 ComfyUI 本体。

    **必须用普通子进程，不能用 launchd**：ComfyUI 的代码与 venv 在外接盘
    /Volumes/SSD-HFS，macOS 的 TCC 会拒绝 launchd 读它（实测连 cat
    pyvenv.cfg 都报 Operation not permitted）。从已登录的用户进程里起就没这问题。
    """
    if not os.path.exists(COMFY_PY):
        log(f"ComfyUI 不在 {COMFY_PY}，跳过")
        return False
    log("拉起 ComfyUI")
    try:
        subprocess.Popen(
            [COMFY_PY, "main.py", "--listen", "127.0.0.1", "--port", "8188",
             "--disable-auto-launch"],
            cwd=COMFY_HOME,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        # 等端口起来
        for _ in range(40):
            time.sleep(2)
            if comfy_running():
                log("ComfyUI 已起")
                return True
        log("ComfyUI 启动超时")
    except Exception as e:
        log(f"ComfyUI 启动失败：{e}")
    return False


def main():
    report = {"checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
              "containers": [], "engines": [], "actions": []}

    for name in CONTAINERS:
        # 双保险：白名单外的一律不碰（含 NEVER_START 里的退役服务）
        if name in NEVER_START:
            log(f"SKIP {name}（退役服务，禁止拉起）")
            continue
        st = container_state(name)
        # 不在跑就拉起
        if st.get("exists") and st.get("status") != "running":
            st["restarted"] = restart_container(name)
            time.sleep(8)
            st = container_state(name)
            report["actions"].append(f"重启容器 {name}")
        report["containers"].append(st)

    for (label, port) in PORTS:
        alive = port_alive(port)
        report["engines"].append({"name": label, "port": port, "port_alive": alive})
        if not alive:
            report["actions"].append(f"{label} 转发口 {port} 未监听")

    # ComfyUI 本体：转发口在但后端死掉的情况（实测过）要拉起
    if not comfy_running():
        report["actions"].append("ComfyUI 本体未运行")
        start_comfy()
        report["engines"].append({"name": "ComfyUI本体", "running": comfy_running()})

    for (label, url) in ENGINES:
        report["engines"].append({"name": label, "url": url, "api_alive": engine_alive(url)})

    report["ok"] = (all(c.get("status") == "running" for c in report["containers"])
                    and all(e.get("port_alive", True) for e in report["engines"] if "port_alive" in e)
                    and all(e.get("api_alive", True) for e in report["engines"] if "api_alive" in e))

    try:
        tmp = STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE)
    except Exception as e:
        log(f"写状态失败：{e}")

    if report["actions"]:
        log("；".join(report["actions"]))
    else:
        log(f"一切正常（{len(report['containers'])} 容器）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
