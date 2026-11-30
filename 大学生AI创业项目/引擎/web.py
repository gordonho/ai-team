# -*- coding: utf-8 -*-
"""网页版体检入口：Flask 单页，上传参数表 JSON + 填报销单 → 出结论。
刻意做得极简：一个页面、一个表单、一张结果表。
"""
import io, json, os, tempfile
from decimal import Decimal
from flask import Flask, request, render_template_string

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check import 校验, 参数表
from parse import 读任何
from 参数残缺 import 参数完整性

app = Flask(__name__)


def _dec(v):
    """null 放行成 None。绝不 or 0——0 会算出「应发 0 元」再判不可报。"""
    return None if v is None else Decimal(str(v))


def 载参数(d):
    限额 = {}
    for k, v in d.get("住宿限额", {}).items():
        a, b = k.split("|")
        限额[(a, b)] = Decimal(str(v))
    return 参数表(
        住宿限额=限额,
        地区分类=d.get("地区分类", {}),
        伙食标准=_dec(d.get("伙食标准")),
        市内交通标准=_dec(d.get("市内交通标准")),
        报销时限天数=d.get("报销时限天数"),
        网约车口径=d.get("网约车口径"),
        职级映射=d.get("职级映射", {}),
    ), d


页面 = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>差旅费报销体检</title>
<style>
:root{--ink:#1a1d21;--mute:#6b7280;--line:#e5e7eb;--bg:#fafafa;
--ok:#0f7a3d;--okbg:#e8f6ee;--no:#b42318;--nobg:#fdecea;
--q:#9a6700;--qbg:#fff8e1;--u:#5b21b6;--ubg:#f3eefe;}
*{box-sizing:border-box}
body{margin:0;font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
color:var(--ink);background:var(--bg);padding:24px}
.wrap{max-width:880px;margin:0 auto}
h1{font-size:22px;margin:0 0 4px}
.sub{color:var(--mute);font-size:14px;margin-bottom:24px}
.card{background:#fff;border:1px solid var(--line);border-radius:12px;padding:20px;margin-bottom:16px}
label{display:block;font-size:13px;color:var(--mute);margin:12px 0 4px}
input[type=file]{width:100%;padding:10px;border:1px dashed var(--line);border-radius:8px;background:#fff}
textarea{width:100%;min-height:180px;font:13px/1.5 ui-monospace,monospace;padding:10px;
border:1px solid var(--line);border-radius:8px;resize:vertical}
button{background:var(--ink);color:#fff;border:0;border-radius:8px;padding:12px 24px;
font-size:15px;cursor:pointer;margin-top:16px}
button:hover{opacity:.85}
.tag{display:inline-block;padding:2px 10px;border-radius:999px;font-size:13px;font-weight:600}
.t-ok{color:var(--ok);background:var(--okbg)}
.t-no{color:var(--no);background:var(--nobg)}
.t-q{color:var(--q);background:var(--qbg)}
.t-u{color:var(--u);background:var(--ubg)}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;color:var(--mute);font-weight:600}
.why{color:var(--mute);font-size:13px}
.warn{background:var(--qbg);border-left:3px solid var(--q);padding:10px 14px;
border-radius:0 8px 8px 0;font-size:14px;margin:8px 0}
.err{background:var(--nobg);border-left:3px solid var(--no);padding:10px 14px;border-radius:0 8px 8px 0;font-size:14px}
.sum{display:flex;gap:16px;flex-wrap:wrap;margin-top:8px;font-size:14px}
</style></head><body><div class="wrap">
<h1>差旅费报销体检</h1>
<div class="sub">上传报销单 + 粘贴参数表，出三档结论。判不了的会明说，不猜。</div>

<form method="post" enctype="multipart/form-data">
<div class="card">
  <label>① 报销单（CSV 或 Excel）</label>
  <input type="file" name="单子" accept=".csv,.xlsx,.xlsm">
  <label>② 参数表（JSON，粘进来）</label>
  <textarea name="参数">{{参数}}</textarea>
  <button type="submit">开始体检</button>
</div>
</form>

{% if 错误 %}<div class="err">{{错误}}</div>{% endif %}

{% if 结果 %}
<div class="card">
  <h2 style="font-size:16px;margin:0 0 8px">体检结果</h2>
  <div class="why">{{头部}}</div>
  {% if 告警 %}{% for w in 告警 %}<div class="warn">⚠ {{w}}</div>{% endfor %}{% endif %}
  {% if 参缺 %}
    <div class="warn"><strong>参数表不完整</strong>，以下判定将无法成立（不是「无限制」，是「判不了」）：
    {% for 名,后果 in 参缺 %}<br>· {{名}} — {{后果}}{% endfor %}</div>
  {% endif %}
  <table>
    <tr><th>项目</th><th>结论</th><th>依据</th><th>说明</th></tr>
    {% for r in 结果 %}
    <tr>
      <td>{{r.项}}</td>
      <td><span class="tag {{r.类}}">{{r.判定}}</span></td>
      <td class="why">{{r.依据}}</td>
      <td class="why">{{r.说明}}</td>
    </tr>
    {% endfor %}
  </table>
  <div class="sum">{% for k,v in 汇总.items() %}<span>{{k}} <strong>{{v}}</strong></span>{% endfor %}</div>
</div>
{% endif %}
</div></body></html>"""

类映射 = {"可报": "t-ok", "不可报": "t-no", "存疑": "t-q", "未明示": "t-u"}

示例参数 = json.dumps({
    "住宿限额": {"A|司局级": 700, "A|其他": 500},
    "地区分类": {"北京": "A"},
    "伙食标准": 100, "市内交通标准": 80,
    "报销时限天数": 90, "网约车口径": "silent",
    "职级映射": {"正教授": "司局级", "副教授": None},
}, ensure_ascii=False, indent=2)


@app.route("/", methods=["GET", "POST"])
def 首页():
    if request.method == "GET":
        return render_template_string(页面, 参数=示例参数)

    错误 = None; 结果 = None
    f = request.files.get("单子")
    参数文本 = request.form.get("参数", "")
    if not f or not f.filename:
        return render_template_string(页面, 参数=参数文本, 错误="没上传报销单")
    try:
        d = json.loads(参数文本)
        参, _ = 载参数(d)
    except Exception as e:
        return render_template_string(页面, 参数=参数文本, 错误=f"参数表 JSON 解析失败：{e}")

    fd, tmp = tempfile.mkstemp(suffix=os.path.splitext(f.filename)[1])
    os.close(fd)
    f.save(tmp)
    try:
        单, 告警 = 读任何(tmp)
    finally:
        os.unlink(tmp)
    if 单 is None:
        return render_template_string(页面, 参数=参数文本, 错误="读取失败：" + "；".join(告警))

    结果 = [{"项": r.项, "判定": r.判定, "依据": r.依据, "说明": r.说明,
             "类": 类映射.get(r.判定, "")} for r in 校验(单, 参)]
    汇总 = {}
    for r in 结果:
        汇总[r["判定"]] = 汇总.get(r["判定"], 0) + 1
    参缺 = 参数完整性(参).检查()
    头部 = (f"{单.报销人职级}　{单.目的地省份}/{单.目的地城市}　"
            f"{单.出发日} 至 {单.返程日}　票据 {len(单.票据)} 张")
    return render_template_string(页面, 参数=参数文本, 结果=结果, 汇总=汇总,
                                  告警=告警, 参缺=参缺, 头部=头部)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8765))
    app.run(host="127.0.0.1", port=port, debug=False)
