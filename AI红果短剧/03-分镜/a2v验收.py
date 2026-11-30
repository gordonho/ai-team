#!/usr/bin/env python3
"""a2v 口型验收（主判据：嘴部运动能量幅度比 ≥ 1.4；r 仅作参考值）。

用法：
    /opt/homebrew/bin/python3 ~/.hermes/cache/scratch/a2v_verify.py <成片.mp4> [更多.mp4]

判据说明（2026-11-30 Owner 翻案后定稿）
  主判据 = 幅度比 = 嘴部运动能量在【有声帧】的均值 / 在【同区间静默帧】的均值
            门槛 ≥ 1.4   （幅度比 = 1.0 意味着嘴完全不动）
  参考值 = r（嘴部信号与音频 RMS 的相关），lag = 嘴相对声音的滞后帧数
            lag>0 = 嘴比声音晚；lag 符号由脚本内合成自检钉死，不靠记忆

  「暗像素开口占比」这个量**不作为判据**：阳性对照 clip A（引擎判 SYNC、已验收可用）
  在它上面只有 0.984，同样达不到 1.4 —— 它不区分好坏。

两条必须遵守的量法口径
  1) 静默基准只能在**音轨覆盖的帧区间内**取。成片 121 帧 / 5.04s，音轨往往只有前 1–3s；
     其后的无声段带画面漂移，算进基准会把基准抬高、把幅度比压低。
  2) 脸框要**逐帧跟踪**，不能锁死第 0 帧 —— 画面会缩放位移，固定框会慢慢滑到脸上别处。
"""
import subprocess, sys, numpy as np, cv2

FF = '/opt/homebrew/bin/ffmpeg'
casc = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
AMP_GATE = 1.4
R_REF_GOOD = 0.25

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
    print('lag 符号自检通过（lag>0 = 嘴比声音晚）')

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
    det = casc.detectMultiScale(gray[0], 1.05, 4, minSize=(40, 40))
    if not len(det):
        print('%-46s 无脸' % path.split('/')[-1]); return
    bx, by, bw, bh = [int(v) for v in max(det, key=lambda b: b[2]*b[3])]
    cx, cy, cw, ch = bx, by, bw, bh
    dark, motion = [], []
    for i in range(n):
        if i > 0:
            x0 = max(0, cx-cw); y0 = max(0, cy-ch); x1 = min(W, cx+2*cw); y1 = min(H, cy+2*ch)
            d = casc.detectMultiScale(gray[i-1][y0:y1, x0:x1], 1.05, 4,
                                     minSize=(max(20, cw//2), max(20, ch//2)))
            if len(d):
                b = max(d, key=lambda t: t[2]*t[3]); cx, cy, cw, ch = int(b[0]+x0), int(b[1]+y0), int(b[2]), int(b[3])
        x0, x1 = cx+int(cw*0.25), cx+int(cw*0.75)
        y0, y1 = cy+int(ch*0.62), cy+ch
        roi = gray[i][max(0,y0):max(0,y1), max(0,x0):max(0,x1)]
        if roi.size == 0:
            dark.append(np.nan); motion.append(np.nan); continue
        dark.append(float((roi < np.median(roi)-40).mean()))
        if i == 0: motion.append(0.0)
        else:
            a = gray[i][max(0,y0):max(0,y1), max(0,x0):max(0,x1)].astype(np.float32)
            b = gray[i-1][max(0,y0):max(0,y1), max(0,x0):max(0,x1)].astype(np.float32)
            motion.append(float(np.mean(np.abs(a-b))))
    dark = np.array(dark); motion = np.array(motion)

    in_audio = np.zeros(n, bool); in_audio[:audio_frames] = True
    thr = max(0.02, float(np.percentile(rms[:audio_frames], 55))) if audio_frames else 0.02
    voice = (rms > thr) & in_audio
    quiet = (~voice) & in_audio
    if voice.sum() < 4 or quiet.sum() < 4:
        print('%-46s 有声/静默帧不足（%d/%d），无法判定' % (path.split('/')[-1], int(voice.sum()), int(quiet.sum())))
        return
    k = np.ones(3)/3
    sd = np.convolve(np.nan_to_num(motion), k, 'same'); sr = np.convolve(rms, k, 'same')
    lag, r = best_lag(sd, rms, voice)
    amp = motion[voice].mean()/max(motion[quiet].mean(), 1e-9)
    rng = np.random.default_rng(5); ia = np.arange(n)[voice]
    null = np.array([abs(pearson(sd[ia][rng.permutation(len(ia))], sr[ia])) for _ in range(2000)])
    p = float((null >= abs(r)).mean())
    amp_dark = dark[voice].mean()/max(dark[quiet].mean(), 1e-9)
    verdict = '过' if amp >= AMP_GATE else '不过'
    print('%-46s 幅度比(运动能量) %.3f [1.4 → %s] | 参考 r=%+.3f @lag%+d p=%.3f | 暗像素比 %.3f(不作判据) | 有声%d/静默%d帧 脸框%dx%d' % (
        path.split('/')[-1], amp, verdict, r, lag, p, amp_dark,
        int(voice.sum()), int(quiet.sum()), bw, bh))

if __name__ == '__main__':
    selftest()
    for p in sys.argv[1:]:
        check(p)
