#!/usr/bin/env python3
"""
<aikiss>
{
  "unit_id": "config_loader",
  "purpose": "Single-source-of-truth YAML configuration loader, validator, .env loader, and model/endpoint/escalation resolver.",
  "temporal_mode": "stateless",
  "inputs": {
    "config_path": "path/to/config.yaml",
    "env_path": "path/to/.env"
  },
  "outputs": {
    "resolved": "Validated config dict, runtime provider endpoint/credential metadata, and role routing tuples"
  }
}
</aikiss>
"""
# AIKISS: WORKSPACE by Milan Kazarka
# Author: Milan Kazarka (https://www.linkedin.com/in/milankazarka/ | milan.kazarka.office@gmail.com)
# Architecture: AIKISS (https://aikiss.dev)
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = ROOT / "config.yaml"
DEFAULT_ENV_PATH = ROOT / ".env"

SUPPORTED_DIALECTS = frozenset({"gemini", "ollama", "openai_compat", "anthropic"})
BLOCKED_PORT_ENV_VARS = (
    "PORT",
    "GRADIO_SERVER_PORT",
    "SERVER_PORT",
    "GRADIO_SERVER_NAME",
)


def _unquote_env_value(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in {'"', "'"}:
        return val[1:-1]
    return val


def load_env_file(env_path: Path | str | None = None, override: bool = False) -> None:
    """Loads KEY=VALUE pairs from .env into os.environ without touching port variables."""
    path = Path(env_path) if env_path is not None else DEFAULT_ENV_PATH
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip()
        if not key or key in BLOCKED_PORT_ENV_VARS:
            continue
        val = _unquote_env_value(v)
        if override:
            os.environ[key] = val
        else:
            os.environ.setdefault(key, val)


def validate_config(cfg: dict[str, Any]) -> None:
    """Validates providers, dialects, role mappings, and routing/escalation targets in config.yaml."""
    if not isinstance(cfg, dict):
        raise ValueError("config.yaml must parse to a YAML mapping.")

    providers = cfg.get("providers")
    if not isinstance(providers, dict) or not providers:
        raise ValueError("config.yaml must define a non-empty 'providers:' mapping.")

    for prov_name, p_cfg in providers.items():
        if not isinstance(p_cfg, dict):
            raise ValueError(f"Provider '{prov_name}' in config.yaml must be a mapping.")
        dialect = str(p_cfg.get("dialect") or "").strip().lower()
        if dialect not in SUPPORTED_DIALECTS:
            allowed = ", ".join(sorted(SUPPORTED_DIALECTS))
            raise ValueError(
                f"Provider '{prov_name}' has invalid dialect '{dialect}' in config.yaml (expected one of: {allowed})."
            )
        if not str(p_cfg.get("base_url") or "").strip() and not str(p_cfg.get("base_url_env") or "").strip():
            raise ValueError(f"Provider '{prov_name}' in config.yaml must define 'base_url' or 'base_url_env'.")

    roles = cfg.get("roles")
    if not isinstance(roles, dict) or not roles:
        raise ValueError("config.yaml must define a non-empty 'roles:' mapping.")

    default_role = roles.get("default") if isinstance(roles.get("default"), dict) else {}
    default_prov = str(default_role.get("provider") or "").strip().lower()

    for role_name, r_cfg in roles.items():
        if not isinstance(r_cfg, dict):
            raise ValueError(f"Role '{role_name}' in config.yaml must be a mapping.")
        prov = str(r_cfg.get("provider") or default_prov).strip().lower()
        if not prov or prov not in providers:
            raise ValueError(f"Role '{role_name}' references unknown provider '{prov}' in config.yaml.")
        p_cfg = providers[prov]
        model = str(r_cfg.get("model") or p_cfg.get("default_model") or "").strip()
        if not model:
            raise ValueError(
                f"Role '{role_name}' has no 'model' and provider '{prov}' has no 'default_model' in config.yaml."
            )

        role_esc = r_cfg.get("escalate_to")
        if role_esc is not None:
            if not isinstance(role_esc, dict):
                raise ValueError(f"Role '{role_name}.escalate_to' in config.yaml must be a mapping.")
            if role_esc:
                re_prov = str(role_esc.get("provider") or prov).strip().lower()
                if re_prov not in providers:
                    raise ValueError(
                        f"Role '{role_name}.escalate_to' references unknown provider '{re_prov}' in config.yaml."
                    )

    esc = cfg.get("escalation_target")
    if isinstance(esc, dict) and esc:
        esc_prov = str(esc.get("provider") or "").strip().lower()
        if esc_prov and esc_prov not in providers:
            raise ValueError(f"escalation_target references unknown provider '{esc_prov}' in config.yaml.")

    hyb = cfg.get("hybrid_defaults")
    if isinstance(hyb, dict) and hyb:
        for key in ("architect_provider", "coder_provider", "escalation_provider"):
            h_prov = str(hyb.get(key) or "").strip().lower()
            if h_prov and h_prov not in providers:
                raise ValueError(f"hybrid_defaults.{key} references unknown provider '{h_prov}' in config.yaml.")

    fb = cfg.get("local_fallback")
    if isinstance(fb, dict) and fb:
        fb_prov = str(fb.get("provider") or "").strip().lower()
        if fb_prov and fb_prov not in providers:
            raise ValueError(f"local_fallback references unknown provider '{fb_prov}' in config.yaml.")


def load_config(
    config_path: Path | str | None = None,
    load_env: bool = True,
    override_env: bool = False,
) -> dict[str, Any]:
    """Loads and validates config.yaml as the single source of truth."""
    if load_env:
        load_env_file(override=override_env)

    path = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    if not path.exists():
        raise FileNotFoundError(
            f"Configuration file not found: {path}. Create config.yaml with 'providers:' and 'roles:' definitions."
        )

    with open(path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    validate_config(cfg)
    return cfg


def save_config(cfg: dict[str, Any], config_path: Path | str | None = None) -> None:
    """Validates and writes updated configuration back to config.yaml."""
    validate_config(cfg)
    path = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False)


def get_provider_config(cfg: dict[str, Any], provider: str) -> dict[str, Any]:
    """Returns the raw provider entry from config.yaml or raises ValueError."""
    p = str(provider or "").strip().lower()
    providers = cfg.get("providers") or {}
    if p not in providers or not isinstance(providers[p], dict):
        known = ", ".join(providers.keys()) or "(none)"
        raise ValueError(f"Unknown provider '{provider}' in config.yaml. Configured providers: {known}")
    return providers[p]


def resolve_provider_runtime(cfg: dict[str, Any], provider: str) -> dict[str, Any]:
    """Resolves effective base_url, credentials, models, fallbacks, and options for a provider."""
    p = str(provider or "").strip().lower()
    p_cfg = get_provider_config(cfg, p)

    base_url_env = str(p_cfg.get("base_url_env") or "").strip()
    env_url = os.getenv(base_url_env, "").strip() if base_url_env else ""
    base_url = (env_url or str(p_cfg.get("base_url") or "").strip()).rstrip("/")

    api_key_env = str(p_cfg.get("api_key_env") or "").strip()
    api_key_fallback_env = str(p_cfg.get("api_key_fallback_env") or "").strip()
    api_key = os.getenv(api_key_env, "").strip() if api_key_env else ""
    if not api_key and api_key_fallback_env:
        api_key = os.getenv(api_key_fallback_env, "").strip()

    api_key_required = bool(p_cfg.get("api_key_required", bool(api_key_env)))
    default_model = str(p_cfg.get("default_model") or "").strip()
    architect_model = str(p_cfg.get("architect_model") or default_model).strip()
    coder_model = str(p_cfg.get("coder_model") or default_model).strip()
    fallback_models = [
        str(m).strip() for m in (p_cfg.get("fallback_models") or []) if m is not None and str(m).strip()
    ]

    return {
        "name": p,
        "label": str(p_cfg.get("label") or p).strip(),
        "dialect": str(p_cfg["dialect"]).strip().lower(),
        "base_url": base_url,
        "base_url_env": base_url_env,
        "api_key_env": api_key_env,
        "api_key_fallback_env": api_key_fallback_env,
        "api_key_required": api_key_required,
        "api_key": api_key,
        "default_model": default_model,
        "architect_model": architect_model,
        "coder_model": coder_model,
        "fallback_models": fallback_models,
        "options": dict(p_cfg.get("options") or {}),
    }


def resolve_role_config(
    cfg: dict[str, Any],
    role: str,
    attempt: int = 1,
) -> tuple[str, str, str, bool]:
    """Resolves (provider, model, thinking, escalated) for an agent role from config.yaml."""
    roles = cfg.get("roles") or {}
    default_cfg = roles.get("default") or {}
    r_cfg = roles.get(role) or default_cfg

    provider = str(r_cfg.get("provider") or default_cfg.get("provider") or "").strip().lower()
    if not provider:
        raise ValueError(f"No provider configured for role '{role}' or 'roles.default' in config.yaml.")

    p_rt = resolve_provider_runtime(cfg, provider)
    model = str(r_cfg.get("model") or p_rt["default_model"] or "").strip()
    if not model:
        raise ValueError(f"No model configured for role '{role}' or provider '{provider}' in config.yaml.")
    thinking = str(r_cfg.get("thinking") or default_cfg.get("thinking") or "high").strip().lower()

    default_auto_esc = int((cfg.get("execution") or {}).get("auto_escalate_attempt", 4))
    auto_esc = int(r_cfg.get("auto_escalate_attempt") or default_auto_esc)
    role_esc = r_cfg.get("escalate_to")
    esc = role_esc if (isinstance(role_esc, dict) and role_esc) else cfg.get("escalation_target")

    if attempt >= auto_esc and isinstance(esc, dict) and esc:
        esc_prov = str(esc.get("provider") or provider).strip().lower()
        esc_rt = resolve_provider_runtime(cfg, esc_prov)
        esc_model = str(esc.get("model") or esc_rt["architect_model"] or esc_rt["default_model"] or "").strip()
        esc_thinking = str(esc.get("thinking") or "high").strip().lower()
        if esc_model and (esc_prov, esc_model, esc_thinking) != (provider, model, thinking):
            return esc_prov, esc_model, esc_thinking, True

    return provider, model, thinking, False


def get_hybrid_defaults(cfg: dict[str, Any]) -> dict[str, str]:
    """Returns validated hybrid_defaults from config.yaml."""
    hyb = cfg.get("hybrid_defaults")
    if not isinstance(hyb, dict) or not hyb:
        raise ValueError("config.yaml is missing 'hybrid_defaults:' section.")

    arch_prov = str(hyb.get("architect_provider") or "").strip().lower()
    coder_prov = str(hyb.get("coder_provider") or "").strip().lower()
    arch_rt = resolve_provider_runtime(cfg, arch_prov)
    coder_rt = resolve_provider_runtime(cfg, coder_prov)

    arch_model = str(hyb.get("architect_model") or arch_rt["architect_model"] or "").strip()
    coder_model = str(hyb.get("coder_model") or coder_rt["coder_model"] or "").strip()
    if not arch_model or not coder_model:
        raise ValueError("hybrid_defaults in config.yaml must resolve both architect_model and coder_model.")

    esc_prov = str(hyb.get("escalation_provider") or arch_prov).strip().lower()
    esc_rt = resolve_provider_runtime(cfg, esc_prov)
    esc_model = str(hyb.get("escalation_model") or arch_model or esc_rt["architect_model"] or "").strip()

    return {
        "architect_provider": arch_prov,
        "architect_model": arch_model,
        "architect_thinking": str(hyb.get("architect_thinking") or "high").strip().lower(),
        "coder_provider": coder_prov,
        "coder_model": coder_model,
        "coder_thinking": str(hyb.get("coder_thinking") or "low").strip().lower(),
        "escalation_provider": esc_prov,
        "escalation_model": esc_model,
        "escalation_thinking": str(hyb.get("escalation_thinking") or "high").strip().lower(),
    }


def get_local_fallback(cfg: dict[str, Any]) -> dict[str, str] | None:
    """Returns validated local_fallback target from config.yaml, or None if not configured."""
    fb = cfg.get("local_fallback")
    if not isinstance(fb, dict) or not fb:
        return None
    prov = str(fb.get("provider") or "").strip().lower()
    if not prov:
        return None
    rt = resolve_provider_runtime(cfg, prov)
    model = str(fb.get("model") or rt["coder_model"] or rt["default_model"] or "").strip()
    if not model:
        raise ValueError(f"local_fallback provider '{prov}' has no model configured in config.yaml.")
    return {
        "provider": prov,
        "model": model,
        "thinking": str(fb.get("thinking") or "low").strip().lower(),
    }