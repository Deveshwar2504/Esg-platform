"""Optional LLM through any OpenAI-compatible endpoint (OpenAI, Groq, Gemini, OpenRouter, Ollama).

The model is only used to plan and to pick a metric for hard questions. It never produces numbers.
Without an API key the platform runs fully on rules and says so in the trace.
"""
import json
import os
import re
import time

import requests

from . import db

PROVIDERS = (
    ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash"),
    ("OPENAI_API_KEY", "https://api.openai.com/v1", "gpt-4o-mini"),
    ("GROQ_API_KEY", "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile"),
    ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1", "openai/gpt-4o-mini"),
)


def resolve():
    """Return (api_key, base_url, model) or None when no LLM provider is configured."""
    key = os.getenv("LLM_API_KEY", "").strip()
    base = os.getenv("LLM_BASE_URL", "").strip()
    model = os.getenv("LLM_MODEL", "").strip()
    if key and model:
        return key, (base or "https://api.openai.com/v1").rstrip("/"), model
    if model and base and ("11434" in base or "ollama" in base.lower()):
        return (key or "ollama"), base.rstrip("/"), model
    for env_key, default_base, default_model in PROVIDERS:
        pval = os.getenv(env_key, "").strip()
        if pval:
            return pval, (base or default_base).rstrip("/"), (model or default_model)
    return None


def configured():
    return resolve() is not None


def active_model():
    cfg = resolve()
    return cfg[2] if cfg else ""


def ask_json(system, user, run_id=None, task_id=None):
    """Return parsed JSON, or None if no LLM is configured or the call fails."""
    cfg = resolve()
    if not cfg:
        return None
    api_key, base, model = cfg
    for attempt in range(1, 4):
        start, usage, detail, ok, result = time.time(), {}, f"attempt {attempt}", 0, None
        try:
            response = requests.post(f"{base}/chat/completions", timeout=60,
                                     headers={"Authorization": f"Bearer {api_key}"},
                                     json={"model": model, "temperature": 0, "messages": [
                                         {"role": "system", "content": system}, {"role": "user", "content": user}]})
            response.raise_for_status()
            body = response.json()
            usage = body.get("usage", {})
            text = body["choices"][0]["message"]["content"]
            result = json.loads(re.search(r"[\[{].*[\]}]", text, re.S).group())
            ok = 1
        except Exception as exc:
            detail += f": {type(exc).__name__}"
        tokens_in, tokens_out = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
        cost = (tokens_in * float(os.getenv("LLM_PRICE_IN_PER_M", 0) or 0) +
                tokens_out * float(os.getenv("LLM_PRICE_OUT_PER_M", 0) or 0)) / 1e6
        db.insert("events", run_id=run_id, task_id=task_id, ts=db.now(), type="llm", name=model,
                  latency_ms=int((time.time() - start) * 1000), tokens_in=tokens_in, tokens_out=tokens_out,
                  cost_usd=cost, ok=ok, detail=detail)
        if ok:
            return result
        time.sleep(attempt)
    return None
