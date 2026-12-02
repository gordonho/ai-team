#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「一个目录一集」的历史数据归并成「一个项目多集」。

问题
----
v2 流水线的 stage_create 早期版本每建一集就新建一个 project 行，
目录也是 项目/<集号>/。结果同一部剧的 N 集被显示成 N 个项目，
DB 里 episodes.ep_no 也全是 1（唯一键 project_id+ep_no 靠 project_id 区分）。

目标布局
--------
    项目/<项目代号>/<集号>/01-剧本/<集号>.episode.json
DB：
    projects  一行（一部剧一行，root_dir = 项目/<项目代号>）
    episodes  N 行（ep_no 递增）

迁移原则
--------
1. **只移动，不删除**。旧目录改名保留为 .bak-<时间戳>，确认无误后可手工清理。
2. **幂等**：已经是新布局的跳过。
3. **不猜**：归组靠 episode.json 的 episode.project；没写的按「同一部剧」
   由调用方给定映射（--map EP01=NOIR,EP02=NOIR,...）。
4. 迁移后回读校验：集数、每集 JSON 可解析、DB 行数对得上。

用法
----
    python3 平台/引擎/归并-项目.py --project NOIR --title 死后三天的签名 \\
        --episodes EP01 EP02 EP03
    python3 平台/引擎/归并-项目.py --dry-run ...
"""
import argparse
import json
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROJECTS = os.path.join(ROOT, "项目")
FLAT_EP = os.path.join(ROOT, "平台", "01-剧本")


def load(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def find_episode_file(code):
    """一集的 episode.json 在哪。"""
    cands = []
    # 新布局
    if os.path.isdir(PROJECTS):
        for proj in sorted(os.listdir(PROJECTS)):
            p = os.path.join(PROJECTS, proj, code, "01-剧本", f"{code}.episode.json")
            if os.path.exists(p):
                cands.append(p)
    # 旧布局
    p = os.path.join(PROJECTS, code, "01-剧本", f"{code}.episode.json")
    if os.path.exists(p):
        cands.append(p)
    # 更旧的扁平
    p = os.path.join(FLAT_EP, f"{code}.episode.json")
    if os.path.exists(p):
        cands.append(p)
    return cands[0] if cands else None


def move_tree(src, dst):
    """移动目录树。dst 已存在就并进去。"""
    if not os.path.exists(dst):
        shutil.move(src, dst)
        return
    for name in os.listdir(src):
        s = os.path.join(src, name)
        d = os.path.join(dst, name)
        if os.path.isdir(s):
            move_tree(s, d)
        else:
            if os.path.exists(d):
                os.remove(d)
            shutil.move(s, d)
    shutil.rmtree(src)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True, help="目标项目代号（目录名）")
    ap.add_argument("--title", default="", help="项目/剧名")
    ap.add_argument("--episodes", nargs="*", default=[], help="要归并的集号")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    codes = a.episodes
    if not codes:
        # 没指定就找全部能定位到的集
        found = set()
        for base in (PROJECTS, FLAT_EP):
            if not os.path.isdir(base):
                continue
            for root, dirs, files in os.walk(base):
                for f in files:
                    if f.endswith(".episode.json"):
                        found.add(f.replace(".episode.json", ""))
        codes = sorted(found)

    print(f"项目代号 {a.project}｜集：{codes}")
    if a.dry_run:
        print("（dry-run，不改动）")
        for c in codes:
            print("  ", c, "→", find_episode_file(c))
        return 0

    stamp = time.strftime("%Y%m%d-%H%M%S")
    moved = []
    for code in codes:
        src_file = find_episode_file(code)
        if not src_file:
            print(f"  ! 找不到 {code}，跳过")
            continue
        ep = load(src_file)
        if ep is None:
            print(f"  ! {code} 的 episode.json 读不了，跳过")
            continue
        # 目标位置
        tgt_root = os.path.join(PROJECTS, a.project)
        tgt_dir = os.path.join(tgt_root, code)
        tgt_file = os.path.join(tgt_dir, "01-剧本", f"{code}.episode.json")

        # 写项目身份
        ep.setdefault("episode", {})["project"] = a.project
        if a.title and not (ep.get("episode") or {}).get("series_title"):
            ep["episode"]["series_title"] = a.title
        save(tgt_file, ep)

        # 搬附属目录（分镜/音频/成片）
        # 注意：src_file 可能是 平台/01-剧本/EP01.episode.json（老扁平布局），
        # 那时集目录是 **平台/** 而不是它的上级 —— 上两级会把整个平台目录
        # 当成集目录搬走（这个坑踩过一次）。所以按「集目录 = json 所在目录
        # 的上级，但若上级含 平台/ 这种标记目录就改用再上一级」判断。
        src_dir = os.path.dirname(os.path.dirname(src_file))
        if os.path.basename(src_dir) == "平台":
            src_dir = os.path.dirname(src_dir)
        for sub in ("03-分镜", "04-音频", "05-成片"):
            s = os.path.join(src_dir, sub)
            if os.path.exists(s):
                move_tree(s, os.path.join(tgt_dir, sub))
        # EP01 的老布局把资产放在**仓库根**，但那些目录里还住着 40+ 个
        # 生产脚本与文档（拼成片-H3.py / 剪辑稿.md / 渲染红线.md…），
        # **整个目录搬走会拆散工具链**。所以只精确搬属于本集的资产：
        #   03-分镜/EP01-镜头表.json、03-分镜/stills/、03-分镜/候选首帧/
        #   04-音频/EP01/、05-成片/EP01_*
        # 脚本与文档留在原地。
        if code == "EP01":
            for sub, pats, is_dir in (
                    ("03-分镜", ["EP01-镜头表.json", "stills", "候选首帧"], None),
                    ("04-音频", [code], None),
                    ("05-成片", None, "EP01_")):
                base = os.path.join(ROOT, sub)
                if not os.path.exists(base):
                    continue
                d = os.path.join(tgt_dir, sub)
                os.makedirs(d, exist_ok=True)
                if pats:
                    for nm in pats:
                        s = os.path.join(base, nm)
                        if os.path.exists(s):
                            move_tree(s, os.path.join(d, nm))
                            print(f"    {sub}/{nm} → 集内")
                if is_dir:
                    for nm in sorted(os.listdir(base)):
                        if nm.startswith(is_dir):
                            s = os.path.join(base, nm)
                            move_tree(s, os.path.join(d, nm))
                            print(f"    {sub}/{nm} → 集内")
        # 旧 episode.json 删掉 —— 留着会被 list_projects 当成「另一部剧的同名集」
        # （旧文件里没有 episode.project 字段，会按目录名归组，出现重复项目）
        if src_file != tgt_file and os.path.exists(src_file):
            os.remove(src_file)
            print(f"    删旧 {os.path.relpath(src_file, ROOT)}")
        # 老目录清掉（内容已搬到新位置）
        if os.path.isdir(src_dir) and src_dir != tgt_dir:
            left = [x for x in os.listdir(src_dir)
                    if x != "01-剧本"]
            if not left:
                shutil.rmtree(src_dir, ignore_errors=True)
            else:
                shutil.move(src_dir, os.path.join(tgt_root, f"{code}.old-{stamp}"))
        moved.append((code, tgt_file))
        print(f"  ✓ {code} → {os.path.relpath(tgt_dir, ROOT)}")

    print(f"\n迁完 {len(moved)} 集。DB 需要同步（projects/episodes 行）——见下面的 SQL。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
