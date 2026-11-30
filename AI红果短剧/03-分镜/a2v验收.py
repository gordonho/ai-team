#!/usr/bin/env python3
"""a2v 口型验收。

主判据（Owner 22:0x 采纳）
  = 嘴部运动能量幅度比 = 有声帧均值 / 同区间静默帧均值，门槛 **≥1.4**
    幅度比 1.0 = 嘴完全不动；Owner 口径的暗像素比同步记录，但不作判据。

  **双条件放行（Owner 22:0x 采纳）**：幅度比 ≥1.4 **且** 嘴比/颊比 >1.5，两个都满足才算过。
  第二条是必须带的**颊 ROI 对照**：嘴部 ROI 的运动能量会吃到整张脸的运动（头部晃动、整体推近），
  所以同时量一块**不该随声动**的颊部。**嘴比/颊比**才是「嘴在独立说话」的判据：
  ≈1 说明嘴和脸同步动，也就是嘴没在说话。只有幅度比、没有对照列会骗人 ——
  0.96s 探针片幅度比 1.71，但嘴比/颊比只有 1.08（假通过）。

  r 与 lag **一律不作结论**（Owner 撤回）：R2 的 lag p=0.553 不显著，R3 两套脚本一个 −8
  一个 +10，方向相反，这个量在这里没有分辨力。脚本仍输出 r/lag 供追溯。

量法口径（踩过的坑，别改）
  1) 静默基准只能在**音轨覆盖的帧区间内**取。成片固定 121 帧 / 5.04s，音轨常只有前 1–3s；
     其后是无声画面漂移，算进基准会把幅度比抬高或压低（同一文件两种基准能算出 0.705 / 0.993）。
  2) 脸框要**逐帧跟踪**，不能锁第 0 帧（画面会缩放位移，固定框会慢慢滑出脸）。

用法：
    /opt/homebrew/bin/python3 03-分镜/a2v验收.py <成片.mp4> [更多.mp4]
"""
import subprocess, sys, os, json, numpy as np, cv2

FF = '/opt/homebrew/bin/ffmpeg'
casc = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
AMP_GATE = 1.4
MOUTH_OVER_CHEEK_GATE = 1.5

def pearson(a, b):
    a = np.asarray(a, np.float64).ravel(); b = np.asarray(b, np.float64).ravel()
    a = a - a.mean(); b = b - b.mean()
    d = np.sqrt((a*a).sum()*(b*b).sum())
    return float((a*b).sum()/d) if d else float('nan')

def best_lag(mouth, rms, voice):
    n = len(mouth); best = (0, -9.0)
    for lag in range(-8, 9):
        ia = np.arange(n)[voice]; ib = ia + lag
        ok = (ib >= 0) & (ib < n); ia, ib = ia[ok], ib[ok]
        if len(ia) < 4: continue
        x = np.asarray(mouth, np.float64)[ib]; y = np.asarray(rms, np.float64)[ia]
        if x.std() < 1e-9 or y.std() < 1e-9: continue
        c = pearson(x, y)
        if c > best[1]: best = (lag, c)
    return best

def selftest():
    n = 120; t = np.arange(n)
    base = np.where((t >= 30) & (t < 70), np.sin((t-30)/8.0), 0.0)
    voice = base > 0.05
    for name, shift in (('嘴比声晚 3 帧', 3), ('嘴比声早 3 帧', -3), ('同步', 0)):
        lag, r = best_lag(np.roll(base, shift), base, voice)
        assert lag == shift, 'lag 符号约定错：%s 真实 %+d 测得 %+d' % (name, shift, lag)
    print('lag 符号自检通过（lag>0 = 嘴比声音晚）；lag 仅供追溯，不作结论')

def server_box(path):
    """取服务端 sidecar 自报的嘴框（比 Haar 逐帧跟踪稳：镜中场景 Haar 会在真人/倒影间跳）。"""
    for cand in (path + '.json', os.path.splitext(path)[0] + '.mp4.json'):
        if os.path.exists(cand):
            try:
                d = json.load(open(cand))
                m = (d.get('lipsync_align') or {}).get('measured')
                if m and m.get('box'):
                    return m['box'], cand
            except Exception:
                pass
    return None, None

def check(path):
    cap = cv2.VideoCapture(path); fr = []
    while True:
        ok, f = cap.read()
        if not ok: break
        fr.append(f)
    cap.release()
    n = len(fr); H, W = fr[0].shape[:2]
    gray = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in fr]
    pcm = subprocess.run([FF, '-v', 'error', '-i', path, '-vn', '-ac', '1', '-ar', '16000',
                          '-f', 's16le', '-'], capture_output=True, check=True).stdout
    aud = np.frombuffer(pcm, np.int16).astype(np.float32)/32768.0
    spf = max(int(16000/24), 1)
    rms = np.array([float(np.sqrt((aud[i*spf:(i+1)*spf]**2).mean()+1e-12)) if (i+1)*spf <= len(aud) else 0.0
                    for i in range(n)])
    audio_frames = min(n, int(len(aud)*24/16000))
    sbox, sfile = server_box(path)
    det = casc.detectMultiScale(gray[0], 1.05, 4, minSize=(40, 40))
    if not len(det):
        print('%-46s 无脸' % path.split('/')[-1]); return
    bx, by, bw, bh = [int(v) for v in max(det, key=lambda b: b[2]*b[3])]
    cx, cy, cw, ch = bx, by, bw, bh
    fixed = None
    if sbox:
        x0, y0, x1, y1 = [int(v) for v in sbox]
        fixed = (x0, y0, x1-x0, y1-y0)
    mouth, cheek, dark = [], [], []
    for i in range(n):
        if i > 0:
            x0 = max(0, cx-cw); y0 = max(0, cy-ch); x1 = min(W, cx+2*cw); y1 = min(H, cy+2*ch)
            d = casc.detectMultiScale(gray[i-1][y0:y1, x0:x1], 1.05, 4,
                                     minSize=(max(20, cw//2), max(20, ch//2)))
            if len(d):
                b = max(d, key=lambda t: t[2]*t[3]); cx, cy, cw, ch = int(b[0]+x0), int(b[1]+y0), int(b[2]), int(b[3])
        def rect(y0, y1, x0, x1):
            y0 = max(0, y0); y1 = min(H, y1); x0 = max(0, x0); x1 = min(W, x1)
            cur = gray[i][y0:y1, x0:x1]
            prev = gray[i-1][y0:y1, x0:x1] if i > 0 else None
            return cur, prev
        if fixed:
            fx, fy, fw, fh = fixed
            m, _ = rect(fy, fy+fh, fx, fx+fw)
            c_, _ = rect(fy+int(fh*0.30), fy+int(fh*0.52), fx-int(fw*0.30), fx)
        else:
            m, _ = rect(cy+int(ch*0.62), cy+ch, cx+int(cw*0.25), cx+int(cw*0.75))
            c_, _ = rect(cy+int(ch*0.35), cy+int(ch*0.55), cx+int(cw*0.10), cx+int(cw*0.35))
        if m.size == 0 or c_.size == 0:
            mouth.append(np.nan); cheek.append(np.nan); dark.append(np.nan); continue
        dark.append(float((m < 90).sum()))
        if fixed:
            fx, fy, fw, fh = fixed
            pm, pmp = rect(fy, fy+fh, fx, fx+fw)
            pc, pcp = rect(fy+int(fh*0.30), fy+int(fh*0.52), fx-int(fw*0.30), fx)
        else:
            pm, pmp = rect(cy+int(ch*0.62), cy+ch, cx+int(cw*0.25), cx+int(cw*0.75))
            pc, pcp = rect(cy+int(ch*0.35), cy+int(ch*0.55), cx+int(cw*0.10), cx+int(cw*0.35))
        if pmp is None or pcp is None:
            mouth.append(0.0); cheek.append(0.0)
        else:
            mouth.append(float(np.mean(np.abs(pm.astype(np.float32)-pmp.astype(np.float32)))))
            cheek.append(float(np.mean(np.abs(pc.astype(np.float32)-pcp.astype(np.float32)))))
    mouth = np.array(mouth); cheek = np.array(cheek); dark = np.array(dark)

    in_audio = np.zeros(n, bool); in_audio[:audio_frames] = True
    thr = max(0.02, float(np.percentile(rms[:audio_frames], 55))) if audio_frames else 0.02
    voice = (rms > thr) & in_audio
    quiet = (~voice) & in_audio
    if voice.sum() < 4 or quiet.sum() < 4:
        print('%-46s 有声/静默帧不足（%d/%d），无法判定' % (path.split('/')[-1], int(voice.sum()), int(quiet.sum())))
        return
    k = np.ones(3)/3
    sd = np.convolve(np.nan_to_num(mouth), k, 'same'); sr = np.convolve(rms, k, 'same')
    lag, r = best_lag(sd, rms, voice)
    amp = mouth[voice].mean()/max(mouth[quiet].mean(), 1e-9)
    amp_c = cheek[voice].mean()/max(cheek[quiet].mean(), 1e-9)
    amp_d = dark[voice].mean()/max(dark[quiet].mean(), 1e-9)
    oc = amp/max(amp_c, 1e-9)
    # 双条件放行（Owner 22:0x 采纳）：幅度比 ≥1.4 且 嘴比/颊比 >1.5
    pass_amp = amp >= AMP_GATE
    pass_oc = oc > MOUTH_OVER_CHEEK_GATE
    ok = pass_amp and pass_oc
    if ok:
        verdict = '过'
    elif not pass_amp and not pass_oc:
        verdict = '不过(两个条件都不满足)'
    elif not pass_amp:
        verdict = '不过(幅度比不足)'
    else:
        verdict = '不过(嘴与颊同步幅度相同=嘴没独立动)'
    rng = np.random.default_rng(5); ia = np.arange(n)[voice]
    null = np.array([abs(pearson(sd[ia][rng.permutation(len(ia))], sr[ia])) for _ in range(2000)])
    p = float((null >= abs(r)).mean())
    print('%-46s 【%s】 幅度比 %.3f[≥1.4:%s] | 嘴比/颊比 %.2f[>1.5:%s] | 颊对照 %.3f | 暗像素 %.3f(参考) | r=%+.3f@lag%+d p=%.3f(不作结论) | 有声%d/静默%d 脸%dpx ROI=%s' % (
        path.split('/')[-1], verdict, amp, 'Y' if pass_amp else 'N', oc, 'Y' if pass_oc else 'N',
        amp_c, amp_d, r, lag, p,
        int(voice.sum()), int(quiet.sum()), bw, '服务端固定框' if fixed else 'Haar跟踪'))

if __name__ == '__main__':
    selftest()
    for p in sys.argv[1:]:
        check(p)
