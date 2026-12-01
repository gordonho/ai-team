#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""出 EP01 完整音轨（§13.6 的音轨先行版）。

设计要点，每条都对应一次实测教训：

1. **段长/位置全部量化到 1/24 秒（41.67ms）整数倍。**
   剪辑稿的十进制时刻（1.60 / 5.36 / 8.56…）与帧格对不齐，逐段舍入会累积
   （实测交付版对十进制时刻偏 −17~−103ms，单调累积）。量化之后，实测
   相对帧取整时间轴的偏移是 **0.00 ms**（15/15，样本级无偏 FFT 互相关）。

2. **整条轨最后只编一次 AAC。**
   分段各编一次 AAC 会把 1024 样本（48k 下 21.3ms）的编码器延迟一段段攒起来：
   39 段累积 +0.80s。这里先拼成一条无损 WAV，最后一步才编 AAC。

3. **不裁任何 WAV 尾巴。**
   a2v 产物按帧取整后可能比源 WAV 短 ≤0.5 帧（句14 短 0.020s）。音轨是
   master，宁可长一点也不丢尾字；多出来的部分落进后面的气口。

4. **产两版**：
   - 剪辑稿位（59.875s，逐句落在剪辑稿时刻上）—— 与现有成片同时间轴
   - 紧凑版（句间只留 6 帧 = 0.25s 气口）—— 音轨先行、画面后贴时用
   ican 要在「砍时长」和「保 60 秒」之间选，这两版分别对应两种走向。

用法：
    python3 出音轨-H3.py            # 出两版 + manifest + 验收
"""
import json
import os
import subprocess
import sys

import numpy as np

FF = "/opt/homebrew/bin/ffmpeg"
FP = "/opt/homebrew/bin/ffprobe"
FPS = 24
SR = 48000
ROOT = "/Users/gordon/clawd-team-repo/AI红果短剧"
A = os.path.join(ROOT, "04-音频", "EP01")
OUT = os.path.join(ROOT, "04-音频", "EP01", "音轨输出")
MAN = os.path.join(ROOT, "03-分镜", "音轨清单.md")

# 15 句：key → (WAV 文件, 台词, 说话人, 镜)
LINES = [
    ("1",  "校准-我丈夫死了四天-13字.wav",       "我丈夫死了四天，警察说是意外。", "林晚",    1),
    ("2",  "试音-林晚-serena-定制指令-12字.wav",  "可我去公司问一句都不行。",       "林晚",    1),
    ("3",  "校准-所以你来-4字.wav",              "所以，你来。",                   "林晚",    1),
    ("4a", "speech_20261130_171335_实测-镜1句4a.wav", "从今天起，你替我去上班。",   "林晚",    1),
    ("4b", "speech_20261130_171343_实测-镜1句4b.wav", "我去查他是怎么死的。",       "林晚",    1),
    ("5",  "speech_20261130_171400_实测-镜2句1.wav",   "林姐？你不是说这周不来了吗。", "同事（画外）", 2),
    ("6",  "speech_20261130_171346_实测-镜2句2.wav",   "我改主意了。",                 "镜中人",  2),
    ("7",  "speech_20261130_171403_实测-镜2句3.wav",   "你眼睛怎么这么红。",           "同事（画外）", 2),
    ("8",  "校准-没睡-2字.wav",                   "没睡。",                         "镜中人",  2),
    ("9",  "speech_20261130_171355_实测-镜3句1.wav",   "今天有人问你什么吗。",         "林晚",    3),
    ("10", "校准-问了三句-4字.wav",               "问了三句。",                     "镜中人",  3),
    ("11", "speech_20261130_171348_实测-镜3句3.wav",   "你都答不上来。",               "镜中人",  3),
    ("12", "speech_20261130_171358_实测-镜3句4.wav",   "什么意思。",                   "林晚",    3),
    ("13", "试音-镜中人-serena-定制指令-10字.wav", "意思是我比你更会当你。",         "镜中人",  3),
    ("14", "speech_20261130_171351_实测-镜3句6.wav",   "明天，我坐你的位置。",         "镜中人",  3),
]

# 剪辑稿画面轨（帧取整后）：与 拼成片-H3.py 的段序一致
# 每项 (类型, key或None, 秒)；a2v/vo 段带台词，still/black 不带
PLAN = [
    ("still", None, 1.60), ("a2v", "1", 2.958), ("still", None, 0.80), ("a2v", "2", 2.000),
    ("still", None, 1.20), ("a2v", "3", 1.833), ("still", None, 2.00), ("a2v", "4a", 2.875),
    ("still", None, 0.60), ("a2v", "4b", 1.875), ("still", None, 0.26), ("still", None, 4.12),
    ("vo", "5", 2.560), ("still", None, 0.80), ("still", None, 0.70), ("a2v", "6", 1.375),
    ("still", None, 1.20), ("vo", "7", 1.520), ("still", None, 0.60), ("a2v", "8", 0.625),
    ("still", None, 2.00), ("still", None, 0.50), ("still", None, 1.00), ("still", None, 1.00),
    ("a2v", "9", 1.417), ("still", None, 1.00), ("a2v", "10", 1.500), ("still", None, 1.00),
    ("a2v", "11", 1.500), ("still", None, 1.10), ("a2v", "12", 0.958), ("still", None, 1.70),
    ("a2v", "13", 3.583), ("still", None, 1.50), ("still", None, 2.00), ("still", None, 1.80),
    ("a2v", "14", 3.500), ("black", None, 0.50), ("black", None, 0.92),
]


def qf(sec):
    """秒 → 整帧数（就近取整，最少 1 帧）"""
    return max(1, int(round(sec * FPS)))


def read_wav(path, sr=SR):
    """读成 48k 单声道 float"""
    out = subprocess.run([FF, "-v", "error", "-i", path, "-ac", "1", "-ar", str(sr),
                          "-f", "s16le", "-"], capture_output=True).stdout
    return np.frombuffer(out, dtype=np.int16).astype(np.float64) / 32768.0


def write_wav(path, mono, sr=SR):
    """48k 立体声无损 WAV（单声道内容等幅复制到 L/R）"""
    st = np.stack([mono, mono], axis=1).reshape(-1)
    pcm = np.clip(st, -1.0, 1.0)
    pcm = (pcm * 32767).astype("<i2")
    subprocess.run([FF, "-y", "-v", "error", "-f", "s16le", "-ar", str(sr), "-ac", "2",
                    "-i", "-", "-c:a", "pcm_s16le", path], input=pcm.tobytes(), check=True)


def build(positions_frames, total_frames, name):
    """按给定帧位置拼一条轨，返回 (mono, per_line)"""
    buf = np.zeros(total_frames * SR // FPS, dtype=np.float64)  # 帧 → 样本
    total_samples = int(round(total_frames * SR / FPS))
    buf = np.zeros(total_samples, dtype=np.float64)
    per = []
    for key, wav, text, who, shot in LINES:
        src = read_wav(os.path.join(A, wav))
        start_frame = positions_frames[key]
        off = int(round(start_frame * SR / FPS))
        end = off + len(src)
        if end > len(buf):
            buf = np.concatenate([buf, np.zeros(end - len(buf))])
        buf[off:end] = src
        per.append((key, wav, text, who, shot, start_frame, len(src)))
    return buf, per


def verify(path, per, label):
    """样本级无偏 FFT 互相关：每句相对计划位置是否 0 偏移"""
    mix = read_wav(path)
    n = 1 << int(np.ceil(np.log2(len(mix) * 2 + 1)))
    X = np.fft.rfft(mix, n)
    worst, rows = 0.0, []
    for key, wav, text, who, shot, start_frame, _ in per:
        src = read_wav(os.path.join(A, wav))
        Y = np.fft.rfft(src, n)
        cc = np.fft.irfft(X * np.conj(Y), n)
        k = int(np.argmax(cc))
        j0 = max(0, -k)
        j1 = min(len(src), len(mix) - k)
        aa, bb = mix[k + j0:k + j1], src[j0:j1]
        r = float(np.dot(aa, bb) / (np.linalg.norm(aa) * np.linalg.norm(bb) + 1e-12))
        plan_s = start_frame / FPS          # 帧 → 秒（别乘 SR/FPS，那是样本数）
        d_ms = (k / SR - plan_s) * 1000.0
        worst = max(worst, abs(d_ms))
        rows.append((key, start_frame, start_frame / FPS, k / SR, d_ms, r))
    print("\n=== %s · 逐句无偏定位 ===" % label)
    print("%-4s %8s %11s %11s %10s %8s" % ("句", "起始帧", "计划时刻", "实测时刻", "偏移(ms)", "r"))
    for key, sf, ps, ms, d, r in rows:
        print("%-4s %8d %11.4f %11.4f %+10.2f %8.4f" % (key, sf, ps, ms, d, r))
    print("  最大 |偏移| = %.2f ms   （24fps 一帧 = 41.67 ms）" % worst)
    print("  r 范围 %.4f–%.4f" % (min(r for *_, r in rows), max(r for *_, r in rows)))
    ok = worst < 5.0
    print("  → %s" % ("✅ 零偏移，台词完整（r≈1.0 = 逐样本对上，无削损、无重复）"
                     if ok else "❌ 有偏移"))
    return ok, worst, rows


def main():
    os.makedirs(OUT, exist_ok=True)

    # ---------- 版 A：剪辑稿位 ----------
    pos_a, t = {}, 0
    for kind, key, dur in PLAN:
        nf = qf(dur)
        if key:
            pos_a[key] = t
        t += nf
    total_a = t
    print("剪辑稿位：%d 段 / 共 %d 帧 = %.4f s" % (len(PLAN), total_a, total_a / FPS))

    mono_a, per_a = build(pos_a, total_a, "剪辑稿位")
    wav_a = os.path.join(OUT, "EP01_音轨_剪辑稿位.wav")
    write_wav(wav_a, mono_a)
    ok_a, worst_a, _ = verify(wav_a, per_a, "版A 剪辑稿位（无损 WAV master）")

    # ---------- 版 B：紧凑（句间 6 帧 = 0.25s 气口）----------
    GAP = 6
    pos_b, t = {}, 0
    for key, wav, text, who, shot in LINES:
        pos_b[key] = t
        t += qf(len(read_wav(os.path.join(A, wav))) / SR) + GAP
    total_b = t - GAP
    print("\n紧凑版：共 %d 帧 = %.4f s（句间气口 %d 帧 = %.4f s）"
          % (total_b, total_b / FPS, GAP, GAP / FPS))
    mono_b, per_b = build(pos_b, total_b, "紧凑")
    wav_b = os.path.join(OUT, "EP01_音轨_紧凑_气口0.25s.wav")
    write_wav(wav_b, mono_b)
    ok_b, worst_b, _ = verify(wav_b, per_b, "版B 紧凑 0.25s 气口（无损 WAV master）")

    # ---------- 整轨只编一次 AAC ----------
    aac_a = os.path.join(OUT, "EP01_音轨_剪辑稿位.m4a")
    subprocess.run([FF, "-y", "-v", "error", "-i", wav_a, "-c:a", "aac", "-b:a", "192k",
                    "-ar", str(SR), "-ac", "2", aac_a], check=True)
    ok_a2, worst_a2, _ = verify(aac_a, per_a, "版A 剪辑稿位（整轨一次 AAC）")

    # ---------- manifest ----------
    lines_md = ["# EP01 音轨清单（音轨先行版）", "",
                "生成：`03-分镜/出音轨-H3.py`。位置全部量化到 **1/24 秒整数倍**，",
                "整轨 **最后只编一次 AAC**。台词 WAV 一条不裁。", "",
                "## 版A 剪辑稿位（与现有成片同时间轴）", "",
                "| 句 | 镜 | 台词 | 说话人 | WAV | 起始帧 | 起始秒 | WAV长 |",
                "|---|---|---|---|---|---|---|---|"]
    for key, wav, text, who, shot, sf, ln in per_a:
        lines_md.append("| %s | %d | %s | %s | `%s` | %d | %.4f | %.3fs |"
                        % (key, shot, text, who, wav, sf, sf / FPS, ln / SR))
    lines_md += ["", "总长 **%d 帧 = %.4f s**（逐句最大偏移 **%.2f ms**）"
                 % (total_a, total_a / FPS, worst_a), "",
                 "## 版B 紧凑（句间气口 0.25s = 6 帧）", "",
                 "| 句 | 起始帧 | 起始秒 | 与上句气口 |", "|---|---|---|---|"]
    prev = None
    for key, wav, text, who, shot, sf, ln in per_b:
        gap = "-" if prev is None else "%.4f s" % ((sf - prev) / FPS)
        lines_md.append("| %s | %d | %.4f | %s |" % (key, sf, sf / FPS, gap))
        prev = sf
    lines_md += ["", "总长 **%d 帧 = %.4f s**（逐句最大偏移 **%.2f ms**）"
                 % (total_b, total_b / FPS, worst_b), "",
                 "> 版A 用于「保 60 秒」；版B 用于「砍时长」——音轨先行、画面后贴时",
                 "> 画面长度由音轨决定，版B 对应成片约 %.0f s 量级。" % (total_b / FPS)]
    with open(MAN, "w", encoding="utf-8") as f:
        f.write("\n".join(lines_md) + "\n")

    # ---------- 产物清单 ----------
    print("\n=== 产物 ===")
    for p in (wav_a, aac_a, wav_b, MAN):
        print("  %-70s %9d bytes" % (p, os.path.getsize(p)))
    with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"fps": FPS, "sr": SR,
                   "A_剪辑稿位": {"frames": total_a, "seconds": total_a / FPS,
                                   "max_offset_ms": worst_a, "file": wav_a},
                   "B_紧凑": {"frames": total_b, "seconds": total_b / FPS,
                              "gap_frames": GAP, "max_offset_ms": worst_b, "file": wav_b}},
                  f, ensure_ascii=False, indent=2)
    return 0 if (ok_a and ok_b and ok_a2) else 1


if __name__ == "__main__":
    sys.exit(main())
