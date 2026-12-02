#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AB 对比：提交一条 H3 a2v。用法:
  python3 ab_submit.py <label> <still.png> <audio.wav> <prompt_file|null> <frames> [engine_tier]
返回 job id。参数口径照抄 跑全片-H3.sh 的 submit()（已实测可用的那条 job-053）。
"""
import sys, json, urllib.parse, urllib.request

API = 'http://127.0.0.1:8931'

def upload(field, path):
    # curl multipart
    import subprocess
    r = subprocess.run(['curl', '-sS', '-m', '300', '-F', f'{field}=@{path}', f'{API}/upload'],
                       capture_output=True, text=True)
    d = json.loads(r.stdout, strict=False)
    return d.get('path') or d.get('file') or ''

def main():
    label, still, wav = sys.argv[1], sys.argv[2], sys.argv[3]
    pfile = sys.argv[4]
    frames = sys.argv[5] if len(sys.argv) > 5 else '124'
    tier = sys.argv[6] if len(sys.argv) > 6 else 'draft_5s'
    length = sys.argv[7] if len(sys.argv) > 7 else '5s'
    prompt = ''
    if pfile and pfile != 'null':
        prompt = open(pfile, encoding='utf-8').read().strip()
    sp = upload('image', still); wp = upload('audio', wav)
    if not sp or not wp:
        print('UPLOAD_FAIL', sp, wp); return 1
    F = {'mode': 'a2v', 'engine': 'h3', 'h3_tier': tier, 'h3_quality': 'draft',
         'h3_length': length, 'h3_orientation': 'portrait', 'h3_upscale': 'fit_720p',
         'frames': frames, 'seed': '1742511426', 'a2v_scene_sound': 'off',
         'image': sp, 'audio': wp, 'prompt': prompt, 'label': label}
    req = urllib.request.Request(f'{API}/queue/add',
                                 data=urllib.parse.urlencode(F).encode(),
                                 headers={'Content-Type': 'application/x-www-form-urlencoded'})
    out = urllib.request.urlopen(req, timeout=120).read().decode()
    jid = json.loads(out or '{}', strict=False).get('id') or ('ERR:' + out[:300])
    print(jid)
    return 0

if __name__ == '__main__':
    sys.exit(main())
