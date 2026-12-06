"""
unit_id: api
purpose: Swappable LLM/SLM transport adapter. Edit this file to add or customize any cloud API or local inference server.
temporal_mode: full_sample
input_schema:
  - call_params: [provider, model, system_prompt, user_prompt, thinking, timeout_s]
output_schema:
  - tuple: [response_text: str, usage: dict]
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

GEMINI_FALLBACK_CHAIN = [
    "gemini-4-hydrogen",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
]


def _post_json(url: str, payload: dict, headers: dict[str, str], timeout_s: int) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get_json(url: str, headers: dict[str, str] | None = None, timeout_s: int = 8) -> dict:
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
) -> tuple[str, dict]:
    """
    Standardized 1-function entrypoint used by llm.py and cli.py.
    Returns: (response_text, {"model_used": str, "in_tokens": int, "out_tokens": int, "think_tokens": int, "extra": str})
    """
    p = provider.strip().lower()
    clean_model = model.split("/", 1)[-1]

    if p == "gemini":
        return _call_gemini(clean_model, system_prompt, user_prompt, thinking, timeout_s)
    if p == "ollama":
        return _call_ollama(clean_model, system_prompt, user_prompt, timeout_s)
    if p in {"openai", "vllm", "llamacpp", "openrouter", "openai_compat"}:
        return _call_openai_compat(p, clean_model, system_prompt, user_prompt, timeout_s)
    if p == "anthropic":
        return _call_anthropic(clean_model, system_prompt, user_prompt, thinking, timeout_s)

    raise ValueError(f"Unsupported provider '{provider}' in api.py. Add a handler in call_model().")


def check_provider(provider: str, model: str = "") -> tuple[bool, str]:
    """Lightweight connectivity & credential check used by cli.py and preflight checks."""
    p = provider.strip().lower()
    clean_model = model.split("/", 1)[-1]

    if p == "gemini":
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            return False, "GEMINI_API_KEY not set"
        try:
            data = _get_json(f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}", timeout_s=8)
            models = {m.get("name", "").removeprefix("models/") for m in data.get("models", [])}
            note = f"{clean_model} ready" if clean_model and clean_model in models else f"{len(models)} models accessible"
            return True, note
        except urllib.error.HTTPError as exc:
            return False, "Invalid GEMINI_API_KEY (HTTP 400)" if exc.code == 400 else f"HTTP {exc.code}"
        except Exception as exc:
            return False, str(exc)[:90]

    if p == "ollama":
        base = os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
        try:
            data = _get_json(f"{base}/api/tags", timeout_s=3)
            names = [m.get("name", "") for m in data.get("models", [])]
            return True, f"{len(names)} local model(s) at {base}"
        except Exception as exc:
            return False, f"Ollama offline at {base}: {str(exc)[:60]}"

    if p in {"openai", "vllm", "llamacpp", "openrouter", "openai_compat"}:
        default_urls = {
            "openai": "https://api.openai.com/v1",
            "openrouter": "https://openrouter.ai/api/v1",
            "vllm": "http://localhost:8000/v1",
            "llamacpp": "http://localhost:8080/v1",
            "openai_compat": "http://localhost:8080/v1",
        }
        base = os.getenv("OPENAI_BASE_URL", default_urls[p]).rstrip("/")
        api_key = os.getenv("OPENAI_API_KEY", "local-no-key").strip()
        if p in {"openai", "openrouter"} and api_key == "local-no-key":
            return False, "OPENAI_API_KEY not set"
        try:
            data = _get_json(f"{base}/models", headers={"Authorization": f"Bearer {api_key}"}, timeout_s=6)
            count = len(data.get("data", []))
            return True, f"{count} model(s) at {base}"
        except Exception as exc:
            return False, f"Endpoint check failed ({base}): {str(exc)[:70]}"

    if p == "anthropic":
        api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        if not api_key:
            return False, "ANTHROPIC_API_KEY not set"
        return True, "ANTHROPIC_API_KEY present"

    return False, f"Unknown provider '{provider}'"


def list_available_models(provider: str) -> list[str]:
    """Discovers live models from Gemini, Ollama, or OpenAI-compatible servers for the CLI picker."""
    p = provider.strip().lower()
    try:
        if p == "gemini":
            key = os.getenv("GEMINI_API_KEY", "").strip()
            if not key:
                return GEMINI_FALLBACK_CHAIN
            data = _get_json(f"https://generativelanguage.googleapis.com/v1beta/models?key={key}", timeout_s=8)
            found = [
                m.get("name", "").removeprefix("models/")
                for m in data.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])
            ]
            preferred = [m for m in GEMINI_FALLBACK_CHAIN if m in found]
            others = [m for m in found if m not in preferred and "gemini" in m]
            return (preferred + others)[:12] or GEMINI_FALLBACK_CHAIN

        if p == "ollama":
            base = os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
            data = _get_json(f"{base}/api/tags", timeout_s=3)
            return [m.get("name", "") for m in data.get("models", []) if m.get("name")]

        if p in {"openai", "vllm", "llamacpp", "openrouter", "openai_compat"}:
            default_urls = {
                "openai": "https://api.openai.com/v1",
                "openrouter": "https://openrouter.ai/api/v1",
                "vllm": "http://localhost:8000/v1",
                "llamacpp": "http://localhost:8080/v1",
                "openai_compat": "http://localhost:8080/v1",
            }
            base = os.getenv("OPENAI_BASE_URL", default_urls[p]).rstrip("/")
            key = os.getenv("OPENAI_API_KEY", "local-no-key").strip()
            data = _get_json(f"{base}/models", headers={"Authorization": f"Bearer {key}"}, timeout_s=6)
            return [m.get("id", "") for m in data.get("data", []) if m.get("id")][:15]
    except Exception:
        pass
    return []


def _call_gemini(
    model: str, system_prompt: str, user_prompt: str, thinking: str, timeout_s: int
) -> tuple[str, dict]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing from environment")

    chain = [model] + [m for m in GEMINI_FALLBACK_CHAIN if m != model]
    level = thinking.upper() if thinking.lower() in {"low", "medium", "high", "xhigh"} else "HIGH"
    req_timeout = max(timeout_s, 240) if level in {"HIGH", "XHIGH"} else max(timeout_s, 120)
    last_err: Exception | None = None

    for idx, candidate in enumerate(chain):
        if idx > 0:
            sys.stdout.write(f"\r\033[2K    ↳ fallback to {candidate} (thinking={level})\n")
            sys.stdout.flush()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{candidate}:generateContent?key={api_key}"
        use_thinking = True
        for attempt, backoff in enumerate((3.0, 6.0, 12.0), start=1):
            gen_cfg: dict = {"maxOutputTokens": 16384}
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

    raise RuntimeError(f"All Gemini endpoints failed: {last_err}") from last_err


def _call_ollama(model: str, system_prompt: str, user_prompt: str, timeout_s: int) -> tuple[str, dict]:
    base_url = os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
        "options": {"temperature": 0.1, "num_ctx": 8192},
    }
    data = _post_json(f"{base_url}/api/chat", payload, {}, max(timeout_s, 240))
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
    provider: str, model: str, system_prompt: str, user_prompt: str, timeout_s: int
) -> tuple[str, dict]:
    default_urls = {
        "openai": "https://api.openai.com/v1",
        "openrouter": "https://openrouter.ai/api/v1",
        "vllm": "http://localhost:8000/v1",
        "llamacpp": "http://localhost:8080/v1",
        "openai_compat": "http://localhost:8080/v1",
    }
    base_url = os.getenv("OPENAI_BASE_URL", default_urls[provider]).rstrip("/")
    api_key = os.getenv("OPENAI_API_KEY", "local-no-key").strip()
    payload = {
        "model": model,
        "temperature": 0.15,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    data = _post_json(
        f"{base_url}/chat/completions",
        payload,
        {"Authorization": f"Bearer {api_key}"},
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
    model: str, system_prompt: str, user_prompt: str, thinking: str, timeout_s: int
) -> tuple[str, dict]:
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is missing from environment")
    payload: dict = {
        "model": model,
        "max_tokens": 8192,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    if thinking.lower() in {"high", "xhigh"}:
        payload["thinking"] = {"type": "enabled", "budget_tokens": 4096}
    data = _post_json(
        "https://api.anthropic.com/v1/messages",
        payload,
        {"x-api-key": api_key, "anthropic-version": "2023-06-01"},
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