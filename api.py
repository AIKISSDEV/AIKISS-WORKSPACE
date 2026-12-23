#!/usr/bin/env python3
"""
<aikiss>
{
  "unit_id": "api",
  "purpose": "Dialect-driven, model- and endpoint-agnostic LLM/SLM transport adapter reading all URLs, credentials, fallback chains, and options from config.yaml.",
  "temporal_mode": "stateless",
  "inputs": {
    "call_params": ["provider", "model", "system_prompt", "user_prompt", "thinking", "timeout_s", "cfg"]
  },
  "outputs": {
    "tuple": ["response_text: str", "usage: dict"]
  }
}
</aikiss>
"""
# AIKISS: WORKSPACE by Milan Kazarka
# Author: Milan Kazarka (https://www.linkedin.com/in/milankazarka/ | milan.kazarka.office@gmail.com)
# Architecture: AIKISS (https://aikiss.dev)
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

import config_loader


def _active_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    return cfg if cfg is not None else config_loader.load_config()


def _strip_provider_prefix(provider: str, model: str) -> str:
    p = provider.strip().lower()
    raw = model.strip()
    return raw[len(p) + 1 :] if raw.lower().startswith(f"{p}/") else raw


def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout_s: int) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get_json(url: str, headers: dict[str, str] | None = None, timeout_s: int = 8) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def call_model(
    provider: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    thinking: str = "high",
    timeout_s: int = 180,
    cfg: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """
    Standardized entrypoint used by llm.py, loop.py, and cli.py.
    Dispatches strictly by provider dialect resolved from config.yaml.
    """
    rt = config_loader.resolve_provider_runtime(_active_cfg(cfg), provider)
    clean_model = _strip_provider_prefix(provider, model)
    dialect = rt["dialect"]

    if dialect == "gemini":
        return _call_gemini(rt, clean_model, system_prompt, user_prompt, thinking, timeout_s)
    if dialect == "ollama":
        return _call_ollama(rt, clean_model, system_prompt, user_prompt, timeout_s)
    if dialect == "openai_compat":
        return _call_openai_compat(rt, clean_model, system_prompt, user_prompt, timeout_s)
    if dialect == "anthropic":
        return _call_anthropic(rt, clean_model, system_prompt, user_prompt, thinking, timeout_s)

    raise ValueError(f"Unsupported dialect '{dialect}' for provider '{provider}' in config.yaml.")


def check_provider(
    provider: str,
    model: str = "",
    cfg: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Lightweight connectivity & credential check driven by config.yaml provider definitions."""
    rt = config_loader.resolve_provider_runtime(_active_cfg(cfg), provider)
    clean_model = _strip_provider_prefix(provider, model)
    dialect = rt["dialect"]
    base = rt["base_url"]
    api_key = rt["api_key"]
    key_env = rt["api_key_env"] or provider.upper()

    if rt["api_key_required"] and not api_key:
        return False, f"{key_env} not set"

    if dialect == "gemini":
        try:
            url = f"{base}/models?key={api_key}" if api_key else f"{base}/models"
            data = _get_json(url, timeout_s=8)
            models = {m.get("name", "").removeprefix("models/") for m in data.get("models", [])}
            note = f"{clean_model} ready" if clean_model and clean_model in models else f"{len(models)} models accessible"
            return True, note
        except urllib.error.HTTPError as exc:
            return False, f"Invalid {key_env} (HTTP 400)" if exc.code == 400 else f"HTTP {exc.code}"
        except Exception as exc:
            return False, str(exc)[:90]

    if dialect == "ollama":
        try:
            data = _get_json(f"{base}/api/tags", timeout_s=3)
            names = [m.get("name", "") for m in data.get("models", [])]
            return True, f"{len(names)} local model(s) at {base}"
        except Exception as exc:
            return False, f"Endpoint offline at {base}: {str(exc)[:60]}"

    if dialect == "openai_compat":
        token = api_key or "local-no-key"
        try:
            data = _get_json(f"{base}/models", headers={"Authorization": f"Bearer {token}"}, timeout_s=6)
            count = len(data.get("data", []))
            return True, f"{count} model(s) at {base}"
        except Exception as exc:
            return False, f"Endpoint check failed ({base}): {str(exc)[:70]}"

    if dialect == "anthropic":
        return True, f"{key_env} present"

    return False, f"Unsupported dialect '{dialect}' for '{provider}'"


def list_available_models(provider: str, cfg: dict[str, Any] | None = None) -> list[str]:
    """Discovers live models from the provider endpoint or returns configured fallback_models."""
    rt = config_loader.resolve_provider_runtime(_active_cfg(cfg), provider)
    dialect = rt["dialect"]
    base = rt["base_url"]
    api_key = rt["api_key"]
    fallbacks = list(rt["fallback_models"])

    try:
        if dialect == "gemini":
            if rt["api_key_required"] and not api_key:
                return fallbacks
            url = f"{base}/models?key={api_key}" if api_key else f"{base}/models"
            data = _get_json(url, timeout_s=8)
            found = [
                m.get("name", "").removeprefix("models/")
                for m in data.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])
            ]
            preferred = [m for m in fallbacks if m in found]
            others = [m for m in found if m not in preferred]
            return (preferred + others)[:12] or fallbacks

        if dialect == "ollama":
            data = _get_json(f"{base}/api/tags", timeout_s=3)
            found = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
            return found or fallbacks

        if dialect == "openai_compat":
            token = api_key or "local-no-key"
            data = _get_json(f"{base}/models", headers={"Authorization": f"Bearer {token}"}, timeout_s=6)
            found = [m.get("id", "") for m in data.get("data", []) if m.get("id")][:15]
            return found or fallbacks

        if dialect == "anthropic":
            return fallbacks or ([rt["default_model"]] if rt["default_model"] else [])
    except Exception:
        pass
    return fallbacks


def _call_gemini(
    rt: dict[str, Any], model: str, system_prompt: str, user_prompt: str, thinking: str, timeout_s: int
) -> tuple[str, dict[str, Any]]:
    api_key = rt["api_key"]
    if rt["api_key_required"] and not api_key:
        raise RuntimeError(f"{rt['api_key_env'] or 'API key'} is missing from environment")

    chain = [model] + [m for m in rt["fallback_models"] if m != model]
    opts = rt["options"]
    max_out = int(opts.get("max_output_tokens", 16384))
    base = rt["base_url"]
    level = thinking.upper() if thinking.lower() in {"low", "medium", "high", "xhigh"} else "HIGH"
    req_timeout = max(timeout_s, 240) if level in {"HIGH", "XHIGH"} else max(timeout_s, 120)
    last_err: Exception | None = None

    for idx, candidate in enumerate(chain):
        if idx > 0:
            sys.stdout.write(f"\r\033[2K    ↳ fallback to {candidate} (thinking={level})\n")
            sys.stdout.flush()
        url = (
            f"{base}/models/{candidate}:generateContent?key={api_key}"
            if api_key
            else f"{base}/models/{candidate}:generateContent"
        )
        use_thinking = True
        for attempt, backoff in enumerate((3.0, 6.0, 12.0), start=1):
            gen_cfg: dict[str, Any] = {"maxOutputTokens": max_out}
            if use_thinking:
                gen_cfg["thinkingConfig"] = {"thinkingLevel": level}
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": gen_cfg,
            }
            try:
                data = _post_json(url, payload, {}, req_timeout)
                candidates_list = data.get("candidates") or []
                if not candidates_list:
                    raise RuntimeError(f"{candidate} returned no candidates: {json.dumps(data)[:160]}")
                parts = candidates_list[0].get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                if not text:
                    raise RuntimeError(f"{candidate} returned empty text")
                usage = data.get("usageMetadata", {})
                return text, {
                    "model_used": candidate,
                    "in_tokens": usage.get("promptTokenCount", 0),
                    "out_tokens": usage.get("candidatesTokenCount", 0),
                    "think_tokens": usage.get("thoughtsTokenCount", 0),
                    "extra": "",
                }
            except urllib.error.HTTPError as exc:
                last_err = exc
                raw_body = exc.read().decode("utf-8", errors="ignore").replace("\n", " ")[:150]
                sys.stdout.write(f"\r\033[2K    ⚠ {candidate} HTTP {exc.code} (attempt {attempt}): {raw_body}\n")
                sys.stdout.flush()
                if exc.code == 400 and use_thinking and "thinking" in raw_body.lower():
                    use_thinking = False
                    continue
                if exc.code in (400, 401, 403, 404):
                    break
                time.sleep(backoff)
            except Exception as exc:
                last_err = exc
                short_err = str(exc).splitlines()[0][:120]
                sys.stdout.write(f"\r\033[2K    ⚠ {candidate} retry {attempt}/3 in {backoff:.0f}s: {short_err}\n")
                sys.stdout.flush()
                time.sleep(backoff)

    raise RuntimeError(f"All endpoints for provider '{rt['name']}' failed: {last_err}") from last_err


def _call_ollama(
    rt: dict[str, Any], model: str, system_prompt: str, user_prompt: str, timeout_s: int
) -> tuple[str, dict[str, Any]]:
    opts = rt["options"]
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
        "options": {
            "temperature": float(opts.get("temperature", 0.1)),
            "num_ctx": int(opts.get("num_ctx", 8192)),
        },
    }
    data = _post_json(f"{rt['base_url']}/api/chat", payload, {}, max(timeout_s, 240))
    text = data["message"]["content"].strip()
    out_tok = data.get("eval_count", 0)
    eval_ns = data.get("eval_duration", 0)
    tok_s = (out_tok / (eval_ns / 1e9)) if eval_ns > 0 else 0.0
    return text, {
        "model_used": model,
        "in_tokens": data.get("prompt_eval_count", 0),
        "out_tokens": out_tok,
        "think_tokens": 0,
        "extra": f"{tok_s:.1f} tok/s" if tok_s > 0 else "",
    }


def _call_openai_compat(
    rt: dict[str, Any], model: str, system_prompt: str, user_prompt: str, timeout_s: int
) -> tuple[str, dict[str, Any]]:
    api_key = rt["api_key"]
    if rt["api_key_required"] and not api_key:
        raise RuntimeError(f"{rt['api_key_env'] or 'API key'} is missing from environment")

    token = api_key or "local-no-key"
    opts = rt["options"]
    payload: dict[str, Any] = {
        "model": model,
        "temperature": float(opts.get("temperature", 0.15)),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if "max_tokens" in opts:
        payload["max_tokens"] = int(opts["max_tokens"])

    data = _post_json(
        f"{rt['base_url']}/chat/completions",
        payload,
        {"Authorization": f"Bearer {token}"},
        timeout_s,
    )
    text = data["choices"][0]["message"]["content"].strip()
    u = data.get("usage", {})
    return text, {
        "model_used": model,
        "in_tokens": u.get("prompt_tokens", 0),
        "out_tokens": u.get("completion_tokens", 0),
        "think_tokens": 0,
        "extra": "",
    }


def _call_anthropic(
    rt: dict[str, Any], model: str, system_prompt: str, user_prompt: str, thinking: str, timeout_s: int
) -> tuple[str, dict[str, Any]]:
    api_key = rt["api_key"]
    if rt["api_key_required"] and not api_key:
        raise RuntimeError(f"{rt['api_key_env'] or 'API key'} is missing from environment")

    opts = rt["options"]
    max_tokens = int(opts.get("max_tokens", 8192))
    api_version = str(opts.get("anthropic_version", "2023-06-01"))
    think_budget = int(opts.get("thinking_budget_tokens", 4096))

    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    if thinking.lower() in {"high", "xhigh"}:
        payload["thinking"] = {"type": "enabled", "budget_tokens": think_budget}

    data = _post_json(
        f"{rt['base_url']}/messages",
        payload,
        {"x-api-key": api_key, "anthropic-version": api_version},
        timeout_s,
    )
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
    u = data.get("usage", {})
    return text, {
        "model_used": model,
        "in_tokens": u.get("input_tokens", 0),
        "out_tokens": u.get("output_tokens", 0),
        "think_tokens": 0,
        "extra": "",
    }