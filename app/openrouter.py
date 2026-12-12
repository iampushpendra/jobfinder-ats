"""OpenRouter chat client (free models). scripts/daily_blog.py uses it for post intros.

Environment:
    OPENROUTER_API_KEY — required for production use
    OPENROUTER_MODEL   — optional, defaults to free tier models
"""
import os
from typing import Optional

import requests

# Free-tier models on OpenRouter (verified as of 2026-11)
# These models cost $0 per token. Rate limits apply.
DEFAULT_FREE_MODELS = [
    "google/gemma-4-31b-it:free",      # Google Gemma 4 31B — strong instruction following
    "google/gemma-4-26b-a4b-it:free",  # Google Gemma 4 26B MoE — good reasoning
    "nvidia/nemotron-3.5-lightning:free",  # NVIDIA — fast, good for summaries
    "inclusionai/ling-3.2-flash:free",  # Fast hybrid reasoning
]

DEFAULT_MODEL = os.environ.get("OPENROUTER_MODEL", DEFAULT_FREE_MODELS[0])
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


def _api_key() -> str:
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not key:
        raise RuntimeError(
            "OPENROUTER_API_KEY not set. Get a free key at https://openrouter.ai/keys"
        )
    return key


def _call(messages: list, model: Optional[str] = None, temperature: float = 0.7, max_tokens: int = 2000) -> str:
    """Call OpenRouter chat completions with retry fallback across free models."""
    key = _api_key()
    models = [model] if model else DEFAULT_FREE_MODELS
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "HTTP-Referer": os.environ.get("SITE_URL", "https://jobboard.example.com"),
        "X-Title": "Fortune 500 Job Board Content Generator",
    }
    payload = {
        "model": None,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    last_error = None
    for m in models:
        payload["model"] = m
        try:
            resp = requests.post(OPENROUTER_URL, headers=headers, json=payload, timeout=60)
            resp.raise_for_status()
            data = resp.json()
            if "choices" in data and data["choices"]:
                return data["choices"][0]["message"]["content"]
            if "error" in data:
                last_error = f"{m}: {data['error']}"
                continue
        except Exception as e:
            last_error = f"{m}: {e}"
            continue

    raise RuntimeError(f"All OpenRouter models failed. Last error: {last_error}")

