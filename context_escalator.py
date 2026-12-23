#!/usr/bin/env python3
"""
<aikiss>
{
  "unit_id": "context_escalator",
  "purpose": "Stepwise AST context and patch-target escalator that expands from single-symbol slices to call-graph lib dependencies and full-file unlock across retry attempts.",
  "temporal_mode": "full_sample",
  "inputs": {
    "params": "attempt, auto_escalate_attempt, unit_path, test_path, traceback_text, root_dir, surgical_patch_mode"
  },
  "outputs": {
    "artifact": "EscalationPlan with bounded unit/lib/test context, allowed patch targets, and token savings telemetry"
  }
}
</aikiss>
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

CROSS_BOUNDARY_ERRORS = (
    "AttributeError",
    "ImportError",
    "ModuleNotFoundError",
    "SchemaError",
    "TypeError",
    "SystemExit",
)


@dataclass
class EscalationPlan:
    tier: int
    label: str
    reason: str
    unit_context: str
    lib_context: str
    test_context: str
    allowed_targets: list[str]
    allow_full_file: bool
    estimated_tokens: int
    baseline_tokens: int


def _est_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _node_source(lines: list[str], node: ast.AST) -> str:
    start = getattr(node, "decorator_list", None)
    first_line = start[0].lineno if start else getattr(node, "lineno", 1)
    end_line = getattr(node, "end_lineno", first_line)
    return "\n".join(lines[first_line - 1 : end_line])


def _detect_cross_boundary_signals(traceback_text: str) -> list[str]:
    hits = [err for err in CROSS_BOUNDARY_ERRORS if err in traceback_text]
    if re.search(r'(?:File "[^"]*lib/[^"]+\.py"|lib/[A-Za-z0-9_]+\.py)', traceback_text):
        hits.append("lib_frame")
    return hits


def _deepest_unit_line(traceback_text: str, unit_rel: str) -> int | None:
    pattern = re.compile(rf'File "[^"]*{re.escape(unit_rel)}", line (\d+)')
    matches = [int(m.group(1)) for m in pattern.finditer(traceback_text)]
    return matches[-1] if matches else None


def _enclosing_symbol(
    tree: ast.Module, line_no: int | None
) -> ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | None:
    candidates: list[ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef] = []
    if line_no is not None:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                start = getattr(node, "lineno", 0)
                end = getattr(node, "end_lineno", 0)
                if start <= line_no <= end:
                    candidates.append(node)
    if candidates:
        candidates.sort(key=lambda n: getattr(n, "end_lineno", 0) - getattr(n, "lineno", 0))
        return candidates[0]
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "main":
            return node
    return None


def _called_names(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            names.add(sub.id)
        elif isinstance(sub, ast.Attribute):
            names.add(sub.attr)
    return names


def _resolve_local_lib_imports(tree: ast.Module, root: Path) -> dict[Path, set[str]]:
    lib_dir = root / "lib"
    if not lib_dir.exists():
        return {}
    imports: dict[Path, set[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module:
            mod_name = node.module.split(".")[-1] if node.module.startswith("lib.") else node.module
            candidate = lib_dir / f"{mod_name}.py"
            if candidate.exists():
                bucket = imports.setdefault(candidate, set())
                for alias in node.names:
                    if alias.name != "*":
                        bucket.add(alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                mod_name = alias.name.split(".")[-1] if alias.name.startswith("lib.") else alias.name
                candidate = lib_dir / f"{mod_name}.py"
                if candidate.exists():
                    imports.setdefault(candidate, set())
    return imports


def _render_module_skeleton(lines: list[str], tree: ast.Module) -> str:
    parts: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign)):
            parts.append(_node_source(lines, node))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            header_line = lines[node.lineno - 1]
            doc = ast.get_docstring(node)
            doc_line = f'    """{doc.splitlines()[0]}"""' if doc else ""
            parts.append(f"{header_line}\n{doc_line}\n    ..." if doc_line else f"{header_line}\n    ...")
    return "\n".join(parts)


def _render_lib_context(
    lib_imports: dict[Path, set[str]],
    called: set[str],
    root: Path,
    tier: int,
) -> tuple[str, list[str]]:
    sections: list[str] = []
    writable_libs: list[str] = []
    for lib_path, imported_syms in sorted(lib_imports.items()):
        rel = str(lib_path.relative_to(root))
        src = lib_path.read_text(encoding="utf-8")
        if tier >= 3:
            sections.append(f"### {rel} (full)\n```python\n{src.rstrip()}\n```")
            writable_libs.append(rel)
            continue

        lines = src.splitlines()
        tree = ast.parse(src)
        active_syms = imported_syms | (imported_syms & called)
        extracted: list[str] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not active_syms or node.name in active_syms or node.name in called:
                    if tier == 2:
                        extracted.append(_node_source(lines, node))
                        if rel not in writable_libs:
                            writable_libs.append(rel)
                    else:
                        extracted.append(lines[node.lineno - 1])
        if extracted:
            sections.append(f"### {rel}\n```python\n" + "\n\n".join(extracted) + "\n```")
    return "\n\n".join(sections), writable_libs


def _extract_failing_tests(test_path: Path | None, traceback_text: str) -> str:
    if not test_path or not test_path.exists():
        return ""
    failed_names = set(re.findall(r"FAILED\s+\S+::(test_[A-Za-z0-9_]+)", traceback_text))
    if not failed_names:
        return ""
    src = test_path.read_text(encoding="utf-8")
    lines = src.splitlines()
    tree = ast.parse(src)
    snippets = [
        _node_source(lines, node)
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in failed_names
    ]
    if not snippets:
        return ""
    return "### Failing Test Assertions (read-only)\n```python\n" + "\n\n".join(snippets) + "\n```"


def build_escalated_context(
    *,
    attempt: int,
    auto_escalate_attempt: int,
    unit_path: Path,
    test_path: Path | None,
    traceback_text: str,
    root_dir: Path,
    surgical_patch_mode: bool = True,
) -> EscalationPlan:
    unit_rel = str(unit_path.relative_to(root_dir))
    unit_stem = unit_rel[:-3] if unit_rel.endswith(".py") else unit_rel
    unit_src = unit_path.read_text(encoding="utf-8")
    lines = unit_src.splitlines()
    tree = ast.parse(unit_src)

    signals = _detect_cross_boundary_signals(traceback_text)
    if attempt >= max(3, auto_escalate_attempt):
        tier, label = 3, "full_unlock"
        reason = f"attempt={attempt} >= escalation threshold ({auto_escalate_attempt})"
    elif attempt >= 3 or (attempt >= 2 and signals):
        tier, label = 2, "callgraph_expand"
        reason = f"attempt={attempt}, signals={signals or ['retry_3']}"
    else:
        tier, label = 1, "ast_slice"
        reason = f"attempt={attempt} local slice"

    line_no = _deepest_unit_line(traceback_text, unit_rel)
    target_node = _enclosing_symbol(tree, line_no)
    lib_imports = _resolve_local_lib_imports(tree, root_dir)
    baseline_tokens = _est_tokens(unit_src) + sum(_est_tokens(p.read_text(encoding="utf-8")) for p in lib_imports)

    if tier == 1 and target_node is not None and surgical_patch_mode:
        sym_src = _node_source(lines, target_node)
        unit_ctx = f"### {unit_rel}::{target_node.name}\n```python\n{sym_src}\n```"
        lib_ctx, _ = _render_lib_context(lib_imports, _called_names(target_node), root_dir, tier=1)
        allowed = [f"{unit_stem}::{target_node.name}", unit_rel]
        return EscalationPlan(
            tier=1,
            label=label,
            reason=reason,
            unit_context=unit_ctx,
            lib_context=lib_ctx,
            test_context="",
            allowed_targets=allowed,
            allow_full_file=False,
            estimated_tokens=_est_tokens(unit_ctx + lib_ctx),
            baseline_tokens=baseline_tokens,
        )

    if tier == 2:
        called = _called_names(target_node) if target_node is not None else _called_names(tree)
        skeleton = _render_module_skeleton(lines, tree)
        focused: list[str] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node is target_node or node.name in called:
                    focused.append(_node_source(lines, node))
        focused_block = "\n\n".join(focused) if focused else unit_src
        unit_ctx = (
            f"### {unit_rel} (module skeleton + active call-graph)\n```python\n"
            f"{skeleton}\n\n# --- Active Implementations ---\n{focused_block}\n```"
        )
        lib_ctx, writable_libs = _render_lib_context(lib_imports, called, root_dir, tier=2)
        allowed = [unit_rel, *writable_libs]
        return EscalationPlan(
            tier=2,
            label=label,
            reason=reason,
            unit_context=unit_ctx,
            lib_context=lib_ctx,
            test_context="",
            allowed_targets=allowed,
            allow_full_file=True,
            estimated_tokens=_est_tokens(unit_ctx + lib_ctx),
            baseline_tokens=baseline_tokens,
        )

    unit_ctx = f"### {unit_rel} (full)\n```python\n{unit_src.rstrip()}\n```"
    lib_ctx, writable_libs = _render_lib_context(lib_imports, set(), root_dir, tier=3)
    test_ctx = _extract_failing_tests(test_path, traceback_text)
    allowed = [unit_rel, *writable_libs]
    return EscalationPlan(
        tier=3,
        label=label,
        reason=reason,
        unit_context=unit_ctx,
        lib_context=lib_ctx,
        test_context=test_ctx,
        allowed_targets=allowed,
        allow_full_file=True,
        estimated_tokens=_est_tokens(unit_ctx + lib_ctx + test_ctx),
        baseline_tokens=baseline_tokens,
    )