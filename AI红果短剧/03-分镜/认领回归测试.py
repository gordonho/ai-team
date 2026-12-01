#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""认领逻辑回归测试（2026-12-01）

验证 跑全片-H3.py 的 adopt_existing() 满足六条硬要求：
  1. 认领 job-006 → key 2（镜1句2）
  2. 认领 job-005 → key 10（镜3句2）
  3. 保留 key 1 的 job-053（ican 看片确认版）
  4. 不认领 prompt 不同的 job-004（<d>[English] 截断版）
  5. 不重复提交 key 2 / key 10（台账里已有的跳过）
  6. 不提交 VO key 5 / key 7（镜2 两条同事画外音）

测法：把 跑全片-H3.py 当模块导入，把 LEDGER 指向临时文件，
调 adopt_existing()（只读引擎、不提交），检查返回值和台账写入。
不碰真实台账。
"""
import importlib.util
import json
import os
import sys
import urllib.request

SCRIPT = "/Users/gordon/clawd-team-repo/AI红果短剧/03-分镜/跑全片-H3.py"
TMP_LEDGER = "/Users/gordon/.hermes/cache/scratch/claim_test_ledger.txt"

spec = importlib.util.spec_from_file_location("ph3", SCRIPT)
ph3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ph3)

if os.path.exists(TMP_LEDGER):
    os.unlink(TMP_LEDGER)
ph3.LEDGER = TMP_LEDGER


def status():
    with urllib.request.urlopen(ph3.API + "/status", timeout=30) as r:
        return json.loads(r.read().decode())


d = status()
jobs = ([d.get("current")] or []) + (d.get("queue") or []) + (d.get("history") or [])
by_id = {j.get("id"): j for j in jobs if j}

fails = []


def check(name, ok, detail=""):
    print(("  ✅ " if ok else "  ❌ ") + name + ("   " + detail if detail else ""))
    if not ok:
        fails.append(name)


print("=== 认领逻辑回归测试 ===\n")

# --- 6. VO key 不进 H3 a2v，也不进台账 ---
print("【6】VO key（镜2 两条同事画外音）")
vo_h3 = []
vo_any = []
for k, lb, st, wv, pg in ph3.ITEMS:
    if k not in ph3.VO_KEYS:
        continue
    for j in jobs:
        p = (j or {}).get("params") or {}
        if ph3._same_audio(p.get("audio"), wv):
            vo_any.append((k, j.get("id"), p.get("engine"), p.get("mode")))
            if p.get("engine") == "h3" and p.get("mode") == "a2v":
                vo_h3.append((k, j.get("id")))
check("VO key 5/7 没有 H3 a2v job（历史上那两条是 ltx 旧产物，不算）",
      not vo_h3, f"引擎侧同音频 job: {vo_any}")

# --- 认领（空 done_keys，全量扫描） ---
done_keys = set()
adopted = ph3.adopt_existing(done_keys)
print("\n【认领结果】" + ", ".join(f"{k}→{adopted[k].get('id')}" for k in sorted(adopted)))

# --- 1. job-006 → key 2 ---
j2 = adopted.get("2")
check("1. job-006 → key 2（镜1句2）",
      bool(j2) and j2.get("id") == "j-1a22f6cf288-006",
      f"got {j2.get('id') if j2 else None}")

# --- 2. job-005 → key 10 ---
j10 = adopted.get("10")
check("2. job-005 → key 10（镜3句2）",
      bool(j10) and j10.get("id") == "j-1a22f573da9-005",
      f"got {j10.get('id') if j10 else None}")

# --- 3. key 1 保留 job-053 ---
j1 = adopted.get("1")
check("3. key 1 认领到 job-053（ican 确认版）",
      bool(j1) and j1.get("id") == "j-1a22f3957fe-053",
      f"got {j1.get('id') if j1 else None}")

# --- 4. 不认领 job-004（prompt 被 <d>[English] 截断） ---
p4 = (by_id.get("j-1a22f54cfcf-004") or {}).get("params") or {}
want1 = ph3.PROMPTS["1"].strip()
check("4. job-004 的 prompt 与 PROMPT_1 不同 → 不被 key 1 认领",
      (p4.get("prompt") or "").strip() != want1
      and (j1.get("id") if j1 else None) != "j-1a22f54cfcf-004",
      f"job-004 prompt len={len(p4.get('prompt') or '')} vs PROMPT_1 len={len(want1)}")

# --- 5. 台账写入只覆盖「引擎侧已 done」且不含 VO key ---
ledger_lines = [l for l in open(TMP_LEDGER, encoding="utf-8").read().strip().split("\n") if l]
in_ledger = set()
for l in ledger_lines:
    p = l.split("|")
    if len(p) >= 5 and p[3] == "done":
        in_ledger.add(p[0])
expect = {k for k, j in adopted.items()
          if j.get("status") == "done" and j.get("output_path") and k not in ph3.VO_KEYS}
check("5. 台账写入集合 == 引擎侧已 done 的可认领 key（不含 VO）",
      in_ledger == expect,
      f"ledger={sorted(in_ledger)} expect={sorted(expect)}")
check("5b. VO key 不在台账里", not (in_ledger & ph3.VO_KEYS))

# 5c. done_keys 已有的 key 不被重复写台账（幂等）
done_keys = set(in_ledger)
before = open(TMP_LEDGER, encoding="utf-8").read()
ph3.adopt_existing(done_keys)
after = open(TMP_LEDGER, encoding="utf-8").read()
check("5c. 台账已有的 key 再跑一次不重复写（幂等）", before == after)

# --- output_path 必须来自 history 的 output_path（不是文件名猜测） ---
print("\n【认领到的 output_path 必须等于引擎 history 里的 output_path】")
for k, want in (("1", "j-1a22f3957fe-053"), ("2", "j-1a22f6cf288-006"), ("10", "j-1a22f573da9-005")):
    hist_out = (by_id.get(want) or {}).get("output_path")
    got = (adopted.get(k) or {}).get("output_path")
    check(f"key {k}: output_path 与 history 一致且文件存在",
          bool(hist_out) and hist_out == got and os.path.exists(got or ""),
          os.path.basename(got or ""))

# --- 清理 ---
if os.path.exists(TMP_LEDGER):
    os.unlink(TMP_LEDGER)

print("\n=== 结果：" + ("全部通过" if not fails else f"{len(fails)} 条失败: {fails}") + " ===")
sys.exit(1 if fails else 0)
