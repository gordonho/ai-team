#!/opt/homebrew/bin/python3
"""把 03-分镜/EP01-镜头表.json 的 39 段合并进 平台/01-剧本/EP01.episode.json。

不解析、不反查、不推测：段 id 与绝对帧位原样搬。
合并后跑断言，失败即退出，不写文件。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHOT_TABLE = ROOT / "03-分镜" / "EP01-镜头表.json"
EPISODE = ROOT / "平台" / "01-剧本" / "EP01.episode.json"

EXPECT_SEGMENTS = 39
EXPECT_TOTAL_FRAMES = 1437
EXPECT_LAST_END = 1436


def fail(msg):
    print(f"ASSERT FAIL: {msg}")
    sys.exit(1)


def main():
    table = json.loads(SHOT_TABLE.read_text(encoding="utf-8"))
    segs = table["segments"]

    # ---- 源头自检 ----
    if len(segs) != EXPECT_SEGMENTS:
        fail(f"镜头表段数 {len(segs)} != {EXPECT_SEGMENTS}")
    if sum(s["frames"] for s in segs) != EXPECT_TOTAL_FRAMES:
        fail(f"镜头表总帧 {sum(s['frames'] for s in segs)} != {EXPECT_TOTAL_FRAMES}")
    for s in segs:
        if not isinstance(s["frames"], int) or isinstance(s["frames"], bool):
            fail(f"{s['id']} frames 不是 int: {s['frames']!r}")
        if s["start_frame"] + s["frames"] - 1 != s["end_frame"]:
            fail(f"{s['id']} 帧算术不自洽: {s['start_frame']}+{s['frames']}-1 != {s['end_frame']}")
        if "duration" in s:
            fail(f"{s['id']} 含 duration 字段，禁止")

    # ---- 合并 ----
    ep = json.loads(EPISODE.read_text(encoding="utf-8"))
    shots = ep["shots"]

    # 按 shot 号分组
    by_shot = {}
    for s in segs:
        by_shot.setdefault(str(s["shot"]), []).append(s)

    # 段按 shot 号 1/2/3 归镜；episode.json 的 shot 记录是「句」级（key=1,2,3,4a,4b…），
    # 不是「镜」级，所以 segments 挂在 scene_id（镜号）上，同一镜的所有句共享一份段列表。
    for sh in shots:
        sh["segments"] = []

    anchored = {}
    for sh in shots:
        sid = str(sh.get("scene_id") or "")
        if sid in by_shot and sid not in anchored:
            sh["segments"] = by_shot[sid]
            anchored[sid] = True

    merged = sum(len(v) for v in by_shot.values() if v)

    ep["segments_source"] = "03-分镜/EP01-镜头表.json"
    ep["segments_note"] = "由 merge_segments.py 生成，勿手改；段 id 为执行视角绝对帧位"

    # ---- 断言：展平 ----
    flat = []
    for sh in shots:
        flat.extend(sh.get("segments") or [])

    if len(flat) != EXPECT_SEGMENTS:
        fail(f"展平段数 {len(flat)} != {EXPECT_SEGMENTS}（合并 {merged}）")
    total = sum(s["frames"] for s in flat)
    if total != EXPECT_TOTAL_FRAMES:
        fail(f"展平总帧 {total} != {EXPECT_TOTAL_FRAMES}")
    if flat[0]["start_frame"] != 0:
        fail(f"首段 start_frame {flat[0]['start_frame']} != 0")
    if flat[-1]["end_frame"] != EXPECT_LAST_END:
        fail(f"末段 end_frame {flat[-1]['end_frame']} != {EXPECT_LAST_END}")

    # 帧连续性：下一段 start == 上一段 end + 1
    for a, b in zip(flat, flat[1:]):
        if b["start_frame"] != a["end_frame"] + 1:
            fail(f"帧不连续: {a['id']}.end={a['end_frame']} -> {b['id']}.start={b['start_frame']}")

    # 已渲资产不得丢
    with_asset = [s for s in flat if s.get("asset")]
    if len(with_asset) != 20:
        fail(f"有 asset 的段 {len(with_asset)} != 20")

    # ---- 写回 ----
    EPISODE.write_text(
        json.dumps(ep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )

    print(f"OK segments={len(flat)} total_frames={total} "
          f"first={flat[0]['start_frame']} last={flat[-1]['end_frame']} "
          f"assets={len(with_asset)}")


if __name__ == "__main__":
    main()
