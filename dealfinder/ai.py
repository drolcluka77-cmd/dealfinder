"""Tanek odjemalec za Anthropic Messages API (brez dodatnih knjižnic).

Vsak klic se prišteje v USAGE, da lahko agent na koncu zapiše strošek.
Cene so ocena (USD) in jih nastaviš z okoljskimi spremenljivkami.
"""
import json
import os
import re
import time

import requests

from . import config

API = "https://api.anthropic.com/v1/messages"
PRICE_IN = float(os.environ.get("AI_PRICE_IN", "3"))       # USD / 1M vhodnih tokenov
PRICE_OUT = float(os.environ.get("AI_PRICE_OUT", "15"))    # USD / 1M izhodnih tokenov
PRICE_SEARCH = float(os.environ.get("AI_PRICE_SEARCH", "10"))  # USD / 1000 iskanj

WEB_SEARCH = {"type": "web_search_20250305", "name": "web_search", "max_uses": 8}
WEB_FETCH = {"type": "web_fetch_20250910", "name": "web_fetch", "max_uses": 5}

USAGE = {"input": 0, "output": 0, "searches": 0, "calls": 0}


class AIError(Exception):
    pass


def enabled():
    return bool(config.ANTHROPIC_API_KEY)


def reset_usage():
    for k in USAGE:
        USAGE[k] = 0


def cost_usd(u=None):
    u = u or USAGE
    return round(u["input"] / 1e6 * PRICE_IN + u["output"] / 1e6 * PRICE_OUT + u["searches"] / 1000 * PRICE_SEARCH, 4)


def ask(prompt, system="", tools=None, max_tokens=4000, model=None, max_continues=4):
    """Pošlje sporočilo, vrne besedilo odgovora. Podpira strežniška orodja
    (web_search, web_fetch) in nadaljevanje ob stop_reason == "pause_turn"."""
    if not enabled():
        raise AIError("ANTHROPIC_API_KEY ni nastavljen")
    headers = {
        "x-api-key": config.ANTHROPIC_API_KEY,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    if tools and any(t.get("name") == "web_fetch" for t in tools):
        headers["anthropic-beta"] = os.environ.get("ANTHROPIC_BETA", "web-fetch-2025-09-10")
    messages = [{"role": "user", "content": prompt}]
    texts = []
    for _ in range(max_continues + 1):
        body = {"model": model or config.ANTHROPIC_MODEL, "max_tokens": max_tokens, "messages": messages}
        if system:
            body["system"] = system
        if tools:
            body["tools"] = tools
        for attempt in range(3):
            r = requests.post(API, headers=headers, json=body, timeout=300)
            if r.status_code in (429, 500, 502, 503, 529) and attempt < 2:
                time.sleep(10 * (attempt + 1))
                continue
            break
        if r.status_code != 200:
            raise AIError(f"API {r.status_code}: {r.text[:300]}")
        data = r.json()
        u = data.get("usage") or {}
        USAGE["calls"] += 1
        USAGE["input"] += (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) \
            + (u.get("cache_creation_input_tokens") or 0)
        USAGE["output"] += u.get("output_tokens") or 0
        USAGE["searches"] += ((u.get("server_tool_use") or {}).get("web_search_requests") or 0)
        texts += [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
        if data.get("stop_reason") != "pause_turn":
            break
        messages = messages + [{"role": "assistant", "content": data["content"]}]
    return "\n".join(t for t in texts if t).strip()


def extract_json(text, default=None):
    """Prvi JSON objekt ali seznam v besedilu (tudi znotraj ```json ... ```)."""
    m = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    cand = m.group(1) if m else text
    pairs = sorted((("[", "]"), ("{", "}")), key=lambda p: (cand.find(p[0]) == -1, cand.find(p[0])))
    for opener, closer in pairs:
        i, j = cand.find(opener), cand.rfind(closer)
        if i != -1 and j > i:
            try:
                return json.loads(cand[i:j + 1])
            except ValueError:
                continue
    return default
