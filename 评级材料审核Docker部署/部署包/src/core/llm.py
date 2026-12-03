# -*- coding: utf-8 -*-
"""本地大模型客户端（OpenAI 兼容接口）。

设计约束（都是踩过坑换来的）：

1. **零第三方依赖** —— 只用 urllib，内网机器不用装 request/openai。
2. **温度固定 0 + 结果落盘缓存** —— 同输入必同输出，报告可复现、可审计。
   缓存键 = sha256(model + system + prompt)，改了 prompt 自动失效。
3. **JSON 强约束 + 解析容错** —— 优先 response_format=json_object，
   但多数本地推理后端只做「尽量」，仍要自己剥 ```json 围栏。
4. **失败静默降级 + 熔断** —— 连续失败 3 次就停止后续调用。
   600 页材料不该因为模型挂了而空跑 200 次超时。
5. **全局并发上限** —— GPUStack 单实例后端，实测 8 并发安全、6 留余量。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.I)


def _strip_fence(s: str) -> str:
    s = _FENCE.sub("", s.strip())
    i, j = s.find("{"), s.rfind("}")
    if i >= 0 and j > i:
        return s[i:j + 1]
    return s


def _loads_loose(s: str) -> Optional[dict]:
    """宽松解析：剥围栏 → 截大括号 → 修尾逗号。"""
    if not s:
        return None
    for cand in (s, _strip_fence(s)):
        try:
            v = json.loads(cand)
            if isinstance(v, dict):
                return v
        except Exception:
            pass
    t = _strip_fence(s)
    t = re.sub(r",\s*([}\]])", r"\1", t)
    try:
        v = json.loads(t)
        return v if isinstance(v, dict) else None
    except Exception:
        return None


class LLMClient:
    """OpenAI 兼容 /chat/completions 客户端。"""

    def __init__(self, base_url: str, api_key: str = "", model: str = "",
                 timeout: int = 120, concurrency: int = 6,
                 cache_dir: str = "", max_chars: int = 1200, max_tokens: int = 600):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model or ""
        self.timeout = timeout
        self.concurrency = max(1, min(int(concurrency or 6), 16))
        self.cache_dir = cache_dir or ""
        self.max_chars = max_chars
        self.max_tokens = max_tokens

        self._lock = threading.Lock()
        self._calls = 0
        self._cache_hits = 0
        self._fails = 0
        self._streak_fails = 0
        self._ms_total = 0
        self._broken = False
        self._last_error = ""
        if self.cache_dir:
            os.makedirs(self.cache_dir, exist_ok=True)

    # ---------- 基础 ----------
    def _cache_path(self, key: str) -> str:
        return os.path.join(self.cache_dir, key[:2], key + ".json")

    def _cache_get(self, key: str) -> Optional[dict]:
        if not self.cache_dir:
            return None
        p = self._cache_path(key)
        if not os.path.exists(p):
            return None
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def _cache_put(self, key: str, val: dict) -> None:
        if not self.cache_dir:
            return
        p = self._cache_path(key)
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(val, f, ensure_ascii=False)
        except Exception:
            pass

    def _post(self, path: str, body: dict, timeout: Optional[int] = None) -> dict:
        url = self.base_url + path
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def _get(self, path: str, timeout: int = 8) -> dict:
        url = self.base_url + path
        headers = {"Authorization": "Bearer " + self.api_key} if self.api_key else {}
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    # ---------- 探测 ----------
    def ping(self) -> dict:
        """连通性 + 模型存在性 + 是否真能生成。

        判定分三层，避免「偶发抖动」被当成「模型不可用」：
          reachable —— /models 能否连上（连不上才是真的不可用）
          ok=False + reachable=True + model 不在列表 —— 配置错，需要改配置
          生成超时/繁忙 —— 服务是通的，标记 soft=True，仍算可用（前端显示繁忙）
        """
        out = {"ok": False, "reachable": False, "soft": False, "base_url": self.base_url,
               "model": self.model, "models": [], "detail": "", "latency_ms": 0}
        if not self.base_url:
            out["detail"] = "未配置 base_url"
            return out
        t0 = time.time()
        err = None
        for attempt in range(2):          # 模型实例刚加载完时 /models 可能 503 一次
            try:
                d = self._get("/models", timeout=15)
                out["models"] = sorted(m.get("id", "") for m in (d.get("data") or []))
                err = None
                break
            except Exception as e:
                err = e
                time.sleep(1.0)
        if err is not None:
            out["detail"] = f"连不上 {self.base_url}：{type(err).__name__}: {err}"
            return out
        out["reachable"] = True
        out["latency_ms"] = int((time.time() - t0) * 1000)
        if self.model and out["models"] and self.model not in out["models"]:
            out["detail"] = f"模型 {self.model} 不在可用列表"
            return out
        # 真跑一次，避免「列出来了但生成失败」
        try:
            t1 = time.time()
            r = self._post("/chat/completions", {
                "model": self.model,
                "messages": [{"role": "user", "content": "回复两个字：可用"}],
                "temperature": 0, "max_tokens": 16,
            }, timeout=30)
            txt = ((r.get("choices") or [{}])[0].get("message") or {}).get("content", "")
            out["latency_ms"] = int((time.time() - t1) * 1000)
            out["sample"] = txt.strip()[:40]
            if not txt.strip():
                # 服务能应答（HTTP 200）但内容为空：属模型侧偶发，不判死
                out["ok"] = True
                out["soft"] = True
                out["detail"] = "连通，但本次返回空内容（稍后可重试）"
                return out
            out["ok"] = True
            out["detail"] = "连通且可生成"
        except Exception as e:
            soft = isinstance(e, (TimeoutError, socket.timeout)) or "timed out" in str(e).lower()
            if soft:
                # 生成排队/超时：/models 与鉴权都通过，说明服务在跑，只是忙
                out["ok"] = True
                out["soft"] = True
                out["detail"] = "连通，生成超时（服务繁忙，可稍后重试）"
            else:
                out["detail"] = f"生成失败：{type(e).__name__}: {e}"
        return out

    # ---------- 主调用 ----------
    def chat_json(self, prompt: str, system: str = "", max_tokens: int = 0,
                  retries: int = 1) -> Optional[dict]:
        """返回解析后的 dict；任何失败都返回 None（由调用方降级）。"""
        if self._broken or not self.base_url or not self.model:
            return None
        prompt = (prompt or "")[: self.max_chars * 4]
        key = hashlib.sha256(
            (self.model + "\x00" + system + "\x00" + prompt).encode("utf-8")
        ).hexdigest()

        hit = self._cache_get(key)
        if hit is not None:
            with self._lock:
                self._cache_hits += 1
            return hit

        body = {
            "model": self.model,
            "messages": ([{"role": "system", "content": system}] if system else [])
                        + [{"role": "user", "content": prompt}],
            "temperature": 0,
            "max_tokens": max_tokens or self.max_tokens,
            "response_format": {"type": "json_object"},
        }
        last = ""
        hard_error = False          # 鉴权/路径错：重试无意义，且必须立刻熔断
        for attempt in range(retries + 1):
            t0 = time.time()
            try:
                r = self._post("/chat/completions", body)
                txt = ((r.get("choices") or [{}])[0].get("message") or {}).get("content", "")
                obj = _loads_loose(txt)
                if obj is None:
                    last = "JSON 解析失败：" + (txt or "")[:80].replace("\n", " ")
                    continue
                with self._lock:
                    self._calls += 1
                    self._ms_total += int((time.time() - t0) * 1000)
                    self._streak_fails = 0
                self._cache_put(key, obj)
                return obj
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}"
                if e.code in (400, 401, 403, 404):
                    hard_error = True
                    break  # 配置错，重试无意义
            except Exception as e:
                last = f"{type(e).__name__}: {e}"
            time.sleep(0.4 * (attempt + 1))

        with self._lock:
            self._fails += 1
            self._streak_fails += 1
            self._last_error = last
            # 配置类错误 3 次即熔断；网络抖动/超时/5xx 放宽到 8 次，
            # 否则审核并发时一次集体超时就会把整轮 AI 判死（实测踩过）。
            if self._streak_fails >= (3 if hard_error else 8):
                self._broken = True
        return None

    # ---------- 批量 ----------
    def map_concurrent(self, items: list, fn) -> list:
        """并发执行，保持输入顺序；单项异常返回 None 不影响其他项。"""
        if not items:
            return []

        def safe(x):
            try:
                return fn(x)
            except Exception:
                return None

        n = min(self.concurrency, len(items))
        with ThreadPoolExecutor(max_workers=n) as ex:
            return list(ex.map(safe, items))

    # ---------- 状态 ----------
    def stats(self) -> dict:
        with self._lock:
            n = self._calls
            return {
                "model": self.model, "base_url": self.base_url,
                "calls": n, "cache_hits": self._cache_hits, "fails": self._fails,
                "avg_ms": int(self._ms_total / n) if n else 0,
                "broken": self._broken, "last_error": self._last_error,
            }

    @property
    def broken(self) -> bool:
        return self._broken


# ---------------- 从配置构造 ----------------

DEFAULT_AI_YAML = """
# 本地大模型（规则 + AI 混合审核）
enabled: true
base_url: "http://192.168.180.3/v1"
api_key: "zhishu1940"
model: "deepseek-v41"
timeout: 120
concurrency: 6
max_chars: 1200
max_tokens: 600

# 只对这些语义题启用 AI（规则层无法判定的）
rules:
  L1_说明切题: true      # 截图说明是否只复述界面标题
  L2_纸质搬家: true      # 材料是否仍是纸质病历搬进系统
  L3_条款实质: true      # 材料是否实质证明条款要求的功能点
  L4_危急值闭环: true    # 报告→接收→处置→记录 四环节
  L5_说明质量: true      # 实现方式说明是技术实现还是空话
  L6_场景覆盖: true      # 门诊/住院/急诊是否同系统覆盖

# 成本护栏
max_units: 60            # 单次审核最多送模型的条款块数
max_evidence: 6
"""