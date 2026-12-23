#!/usr/bin/env python3
"""
<aikiss>
{
  "unit_id": "llm",
  "purpose": "Config-driven role-to-provider router (AgentRouter) handling preflight health checks, escalation, local fallback, and usage telemetry.",
  "temporal_mode": "stateful_session",
  "inputs": {
    "role": "Agent role identifier defined in config.yaml (e.g., anna, coder, qa, po, librarian, researcher)",
    "prompts": ["system_prompt", "user_prompt"]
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

from pathlib import Path
from typing import Any, Iterable

import api
import config_loader


class AgentRouter:
    """Routes role-based LLM/SLM calls strictly from config.yaml definitions."""

    def __init__(
        self,
        cfg: dict[str, Any] | None = None,
        config_path: Path | str = config_loader.DEFAULT_CONFIG_PATH,
    ) -> None:
        self.config_path = Path(config_path)
        self.cfg: dict[str, Any] = (
            cfg if cfg is not None else config_loader.load_config(self.config_path)
        )
        self.usage_log: list[dict[str, Any]] = []

    def reload(self) -> dict[str, Any]:
        """Reloads config.yaml and .env from disk."""
        self.cfg = config_loader.load_config(self.config_path)
        return self.cfg

    def resolve_role(self, role: str, attempt: int = 1) -> tuple[str, str, str, bool]:
        """Resolves (provider, model, thinking, escalated) via config_loader."""
        return config_loader.resolve_role_config(self.cfg, role=role, attempt=attempt)

    def preflight_check(
        self,
        roles: Iterable[str] | None = None,
    ) -> tuple[bool, dict[str, tuple[bool, str]]]:
        """
        Verifies provider credentials and endpoint reachability for active roles
        defined in config.yaml without hardcoding provider names or URLs.
        """
        target_roles = list(roles) if roles is not None else list((self.cfg.get("roles") or {}).keys())
        provider_cache: dict[tuple[str, str], tuple[bool, str]] = {}
        results: dict[str, tuple[bool, str]] = {}
        all_ok = True

        for role_name in target_roles:
            provider, model, _, _ = self.resolve_role(role_name, attempt=1)
            cache_key = (provider, model)
            if cache_key not in provider_cache:
                ok, note = api.check_provider(provider, model, self.cfg)
                provider_cache[cache_key] = (ok, f"{provider}/{model}: {note}")
            role_ok, detail = provider_cache[cache_key]
            results[role_name] = (role_ok, detail)
            if not role_ok:
                all_ok = False

        return all_ok, results

    def ask(
        self,
        role: str,
        system_prompt: str,
        user_prompt: str,
        attempt: int = 1,
        timeout_s: int = 180,
        allow_local_fallback: bool = True,
    ) -> tuple[str, dict[str, Any]]:
        """Executes a prompt for a role using config.yaml routing and optional local_fallback."""
        provider, model, thinking, escalated = self.resolve_role(role, attempt=attempt)
        try:
            text, usage = api.call_model(
                provider=provider,
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                thinking=thinking,
                timeout_s=timeout_s,
                cfg=self.cfg,
            )
            enriched = self._record_usage(
                role=role,
                provider=provider,
                escalated=escalated,
                fallback_used=False,
                usage=usage,
            )
            return text, enriched
        except Exception as primary_err:
            if not allow_local_fallback:
                raise
            fb = config_loader.get_local_fallback(self.cfg)
            if not fb or (fb["provider"], fb["model"]) == (provider, model):
                raise
            text, usage = api.call_model(
                provider=fb["provider"],
                model=fb["model"],
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                thinking=fb["thinking"],
                timeout_s=timeout_s,
                cfg=self.cfg,
            )
            enriched = self._record_usage(
                role=role,
                provider=fb["provider"],
                escalated=escalated,
                fallback_used=True,
                usage=usage,
                fallback_reason=str(primary_err).splitlines()[0][:120],
            )
            return text, enriched

    def _record_usage(
        self,
        role: str,
        provider: str,
        escalated: bool,
        fallback_used: bool,
        usage: dict[str, Any],
        fallback_reason: str = "",
    ) -> dict[str, Any]:
        entry = {
            "role": role,
            "provider": provider,
            "model_used": usage.get("model_used", ""),
            "in_tokens": int(usage.get("in_tokens", 0)),
            "out_tokens": int(usage.get("out_tokens", 0)),
            "think_tokens": int(usage.get("think_tokens", 0)),
            "escalated": escalated,
            "fallback_used": fallback_used,
            "extra": usage.get("extra", ""),
        }
        if fallback_reason:
            entry["fallback_reason"] = fallback_reason
        self.usage_log.append(entry)
        return entry

    def usage_summary(self) -> dict[str, int]:
        """Returns aggregate token and call counts across the current session."""
        return {
            "calls": len(self.usage_log),
            "in_tokens": sum(e["in_tokens"] for e in self.usage_log),
            "out_tokens": sum(e["out_tokens"] for e in self.usage_log),
            "think_tokens": sum(e["think_tokens"] for e in self.usage_log),
        }