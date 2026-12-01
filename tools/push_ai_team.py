#!/usr/bin/env python3
"""Push files to github.com/gordonho/ai-team via Git Data API (github.com:443 blocked locally).
Usage: python3 push_ai_team.py "commit message" repo-relative-path ...
Uses remote main head as parent so it never needs a local git push."""
import os, base64, json, sys, subprocess, urllib.request

REPO = "gordonho/ai-team"
ROOT = "/Users/gordon/clawd-team-repo"

def token():
    t = os.environ.get("GITHUB_TOKEN")
    if t:
        return t
    return subprocess.check_output(["gh", "auth", "token"]).decode().strip()

TOK = token()

def api(path, method="GET", data=None):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}{path}", method=method,
        data=json.dumps(data).encode() if data else None,
        headers={"Authorization": f"Bearer {TOK}",
                 "Accept": "application/vnd.github+json",
                 "User-Agent": "openclaw-push"})
    return json.loads(urllib.request.urlopen(req, timeout=60).read().decode())

msg = sys.argv[1]
paths = sys.argv[2:]
head = api("/git/ref/heads/main")["object"]["sha"]
base_tree = api(f"/git/commits/{head}")["tree"]["sha"]

tree = []
for rel in paths:
    full = os.path.join(ROOT, rel)
    b = api("/git/blobs", "POST",
            {"content": base64.b64encode(open(full, "rb").read()).decode(),
             "encoding": "base64"})
    tree.append({"path": rel, "mode": "100644", "type": "blob", "sha": b["sha"]})
    print("blob", rel, b["sha"][:10])

new_tree = api("/git/trees", "POST", {"base_tree": base_tree, "tree": tree})
commit = api("/git/commits", "POST",
             {"message": msg, "tree": new_tree["sha"], "parents": [head]})
api("/git/refs/heads/main", "PATCH", {"sha": commit["sha"]})
print("PUSHED", commit["sha"])
