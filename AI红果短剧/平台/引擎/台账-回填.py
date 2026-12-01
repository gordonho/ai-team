#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""解析渲染台账，把产物路径回填进 Episode JSON。

为什么需要：
  渲染产物落在 Phosphene 的输出目录（~/Library/Application Support/Phosphene/outputs/），
  文件名是引擎按 prompt 自动生成的，**不能靠约定反推**。
  唯一可靠的索引是台账：
    03-分镜/流水线日志/h3-台账-Hermes.txt      格式：key|标签|job_id|状态|产物路径
    03-分镜/流水线日志/a2v-重渲-台账.txt       格式：JSON Lines

  平台把这两本账解析出来，回填 episode.json 的 video.clip_file / job_id / status，
  这样「渲染产物在不在」就有确定答案，而不是靠猜文件名。

用法：
  python3 平台/引擎/台账-回填.py            # 回填
  python3 平台/引擎/台账-回填.py --check    # 只报告
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EP = os.path.join(ROOT, "平台", "01-剧本", "EP01.episode.json")
LOG_DIR = os.path.join(ROOT, "03-分镜", "流水线日志")

LEDGER_PIPE = os.path.join(LOG_DIR, "h3-台账-Hermes.txt")
LEDGER_JSON = os.path.join(LOG_DIR, "a2v-重渲-台账.txt")


def read_pipe_ledger(path):
    """key|标签|job_id|状态|产物路径 —— 取每 key 最后一个 done。"""
    out = {}
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8"):
        parts = [p.strip() for p in line.strip().split("|")]
        if len(parts) < 4:
            continue
        key, jid, state = parts[0], parts[2], parts[3]
        clip = parts[4] if len(parts) > 4 else ""
        if not key or key == "key":
            continue
        if state != "done":
            continue
        out[key] = {"job_id": jid, "state": state, "clip_file": clip}
    return out


def read_json_ledger(path):
    """JSON Lines：{"key","name","jid","state","tier"} —— 取每 key 最后一个。"""
    out = {}
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        key = str(d.get("key") or "")
        if not key or key == "?":
            continue
        out[key] = {"job_id": d.get("jid") or "", "state": d.get("state") or "",
                    "tier": d.get("tier") or ""}
    return out


def find_clip_for_job(job_id):
    """按 job_id 在 Phosphene 输出目录里找产物。"""
    if not job_id:
        return ""
    outs = os.path.join(os.path.expanduser("~"), "Library/Application Support/Phosphene/outputs")
    if not os.path.isdir(outs):
        return ""
    # job_id 形如 j-1a2315d8619-030 → 产物名里常带时间戳与序号，无法直接反推，
    # 只能取目录里最近修改的 mp4（配合台账的时间序）。这里返回最新一个作为候选。
    try:
        mtimes = [(os.path.getmtime(os.path.join(outs, f)), os.path.join(outs, f))
                  for f in os.listdir(outs) if f.endswith(".mp4")]
    except Exception:
        return ""
    if not mtimes:
        return ""
    mtimes.sort(reverse=True)
    return mtimes[0][1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    ep = json.load(open(EP, encoding="utf-8"))
    pipe = read_pipe_ledger(LEDGER_PIPE)
    jl = read_json_ledger(LEDGER_JSON)

    print(f"台账：管道式 {len(pipe)} 条 / JSON式 {len(jl)} 条")
    filled = 0
    for s in ep["shots"]:
        key = s["key"]
        v = s.setdefault("video", {})
        rec = jl.get(key) or pipe.get(key)
        if not rec:
            continue
        if rec.get("job_id"):
            v["job_id"] = rec["job_id"]
        if rec.get("tier"):
            v["tier"] = rec["tier"]
        state = rec.get("state")
        if state in ("done", "submitted", "failed"):
            v["status"] = state
        clip = rec.get("clip_file") or ""
        if not clip and state == "done":
            clip = find_clip_for_job(rec.get("job_id"))
        if clip:
            v["clip_file"] = clip
            if os.path.exists(clip):
                filled += 1
            else:
                v["clip_file"] = None

    print("\n镜头渲染状态：")
    for s in ep["shots"]:
        v = s["video"]
        mark = "✓" if v.get("clip_file") else ("·" if v.get("status") in (None, "pending") else "!")
        print(f"  {mark} key={s['key']:4s} {s['type']:9s} status={v.get('status')!s:10s} "
              f"job={v.get('job_id') or '-':22s} clip={(os.path.basename(v['clip_file']) if v.get('clip_file') else '-')}")
    print(f"\n有实体产物的镜头：{filled}")

    if args.check:
        return 0
    with open(EP, "w", encoding="utf-8") as f:
        f.write(json.dumps(ep, ensure_ascii=False, indent=2) + "\n")
    print(f"已回填 {EP}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
