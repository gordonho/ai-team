# -*- coding: utf-8 -*-
"""探活与熔断语义回归。

背景（实测踩坑）：审核并发时模型偶发超时，旧逻辑把 3 次连续失败直接熔断，
前端探活又把「生成超时」笼统显示成「模型不可用」，导致配置正确却一直红着。
本用例锁住四条语义：

1. /models 连不上            → ok=False, reachable=False（真不可用）
2. 模型不在列表              → ok=False, reachable=True（配置错，要改配置）
3. 生成超时（服务繁忙）      → ok=True,  soft=True（不能判死）
4. 网络抖动不立刻熔断        → 需连续 8 次才 broken；鉴权错 3 次即 broken
"""
import socket
import sys
import os
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.llm import LLMClient  # noqa: E402


def mk(models=("deepseek-v41",)):
    c = LLMClient("http://127.0.0.1:9/v1", api_key="k", model="deepseek-v41")
    c._get = lambda path, timeout=8: {"data": [{"id": m} for m in models]}
    return c


def t_reachable_false():
    c = LLMClient("http://127.0.0.1:9/v1", api_key="k", model="deepseek-v41")
    def boom(path, timeout=8):
        raise urllib.error.URLError("connection refused")
    c._get = boom
    c._sleep = None
    d = c.ping()
    assert d["ok"] is False and d["reachable"] is False, d
    assert "连不上" in d["detail"], d
    print("  ok 连不上 → 不可用")


def t_model_missing():
    c = mk(models=("qwen3.5-4b",))
    d = c.ping()
    assert d["ok"] is False and d["reachable"] is True, d
    assert "不在可用列表" in d["detail"], d
    print("  ok 模型不在列表 → reachable 但不可用")


def t_gen_timeout_is_soft():
    c = mk()
    def slow(path, body, timeout=None):
        raise TimeoutError("timed out")
    c._post = slow
    d = c.ping()
    assert d["ok"] is True and d["soft"] is True, d
    assert "繁忙" in d["detail"], d
    print("  ok 生成超时 → 标记繁忙而非不可用")


def t_empty_content_is_soft():
    c = mk()
    c._post = lambda path, body, timeout=None: {"choices": [{"message": {"content": ""}}]}
    d = c.ping()
    assert d["ok"] is True and d["soft"] is True, d
    print("  ok 返回空内容 → 标记繁忙")


def t_transient_streak_8():
    c = mk()
    c._post = lambda path, body, timeout=None: (_ for _ in ()).throw(TimeoutError("timed out"))
    for _ in range(7):
        assert c.chat_json("x", retries=0) is None
    assert c.broken is False, "7 次网络抖动不该熔断"
    c.chat_json("x", retries=0)
    assert c.broken is True, "第 8 次才熔断"
    print("  ok 网络抖动连续 8 次才熔断")


def t_hard_error_streak_3():
    c = mk()
    def unauthorized(path, body, timeout=None):
        raise urllib.error.HTTPError(path, 401, "Unauthorized", {}, None)
    c._post = unauthorized
    for _ in range(3):
        assert c.chat_json("x", retries=0) is None
    assert c.broken is True, "鉴权错 3 次必须熔断"
    assert "401" in c.stats()["last_error"], c.stats()
    print("  ok 鉴权错 3 次熔断 + last_error 落库")


if __name__ == "__main__":
    for fn in (t_reachable_false, t_model_missing, t_gen_timeout_is_soft,
               t_empty_content_is_soft, t_transient_streak_8, t_hard_error_streak_3):
        fn()
    print("全部通过：探活分层 + 抖动放宽熔断。")
