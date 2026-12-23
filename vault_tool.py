#!/usr/bin/env python3
"""
<aikiss>
{
  "unit_id": "vault_tool",
  "purpose": "Deterministic handoff packager, <aikiss> AST manifest & call-graph spec extractor for lib/ and units/, capability tree initializer, and vault search/inspect CLI.",
  "temporal_mode": "full_sample",
  "inputs": {
    "workspace": "ARCH.md, brief/goal.md, handoff/HANDOFF.md, verified lib/*, units/*, and matching tests/test_*"
  },
  "outputs": {
    "vault": "vault/bundles/<timestamp>_<slug>/{SPEC.md,ARCH.md,HANDOFF.md,lib/*,units/*,tests/*}, vault/INDEX.jsonl, and vault/TREE.md"
  }
}
</aikiss>
"""
# AIKISS: WORKSPACE by Milan Kazarka
# Author: Milan Kazarka (https://www.linkedin.com/in/milankazarka/ | milan.kazarka.office@gmail.com)
# Architecture: AIKISS (https://aikiss.dev)
from __future__ import annotations

import argparse
import ast
import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    import ast_context
except ImportError:  # pragma: no cover
    ast_context = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parent
DEFAULT_VAULT_DIR = ROOT / "vault"

DEFAULT_TREE_HEADER = """# AIKISS: WORKSPACE Vault Capability Tree

> Auto-maintained capability map of verified units, `lib/` modules, classes, and tests across completed `AIKISS: WORKSPACE` runs.
> Use `python3 vault_tool.py inspect <bundle>/<unit_or_lib>` to view full function/class signatures, line budgets, and schemas.

## data_ingestion/

## feature_engineering/

## modeling_and_signals/

## evaluation_and_backtest/

## diagnostics_and_reporting/

## uncategorized/
"""


def _unparse(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:
        return ""


def _first_line(text: str | None) -> str:
    if not text:
        return ""
    for line in text.strip().splitlines():
        clean = line.strip()
        if clean and not clean.startswith("<aikiss>"):
            return clean
    return ""


def _slugify(text: str, max_len: int = 36) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "_", text.lower()).strip("_")
    return (clean[:max_len].strip("_")) or "pipeline"


def ensure_vault(vault_dir: Path) -> None:
    (vault_dir / "bundles").mkdir(parents=True, exist_ok=True)
    index_path = vault_dir / "INDEX.jsonl"
    if not index_path.exists():
        index_path.write_text("", encoding="utf-8")
    tree_path = vault_dir / "TREE.md"
    if not tree_path.exists():
        tree_path.write_text(DEFAULT_TREE_HEADER.strip() + "\n", encoding="utf-8")


def parse_arch_units(arch_path: Path) -> list[dict[str, str]]:
    if not arch_path.exists():
        return []
    text = arch_path.read_text(encoding="utf-8")
    blocks = re.split(r"(?m)^###\s+UNIT:\s*", text)
    units: list[dict[str, str]] = []
    for blk in blocks[1:]:
        lines = blk.strip().splitlines()
        if not lines:
            continue
        unit_id = lines[0].strip()
        meta: dict[str, str] = {"unit_id": unit_id}
        for ln in lines[1:]:
            m = re.match(r"^\s*-\s*([a-zA-Z0-9_]+)\s*:\s*(.+)$", ln)
            if m:
                meta[m.group(1).strip().lower()] = m.group(2).strip()
        units.append(meta)
    return units


def infer_project_slug(root: Path, explicit_slug: str = "") -> str:
    if explicit_slug.strip():
        return _slugify(explicit_slug)
    goal_path = root / "brief" / "goal.md"
    if goal_path.exists():
        text = goal_path.read_text(encoding="utf-8")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        if lines:
            return _slugify(" ".join(lines[0].split()[:6]))
    return "run"


def _flatten_io_field(val: Any) -> list[str]:
    if isinstance(val, dict):
        return [f"{k}: {v}" for k, v in val.items()]
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str) and val.strip():
        return [val.strip()]
    return []


def parse_structured_header(doc_or_comment: str) -> dict[str, Any]:
    """Parses <aikiss> JSON manifest or legacy YAML-style docstring metadata."""
    info: dict[str, Any] = {
        "unit_id": "",
        "purpose": "",
        "temporal_mode": "",
        "input_schema": [],
        "output_schema": [],
        "summary": "",
        "aikiss_manifest": {},
    }
    if not doc_or_comment:
        return info

    m_ak = re.search(r"<aikiss>\s*(\{.*?\})\s*</aikiss>", doc_or_comment, re.DOTALL)
    if m_ak:
        try:
            manifest = json.loads(m_ak.group(1))
            if isinstance(manifest, dict):
                info["aikiss_manifest"] = manifest
                info["unit_id"] = str(manifest.get("unit_id", "")).strip()
                info["purpose"] = str(manifest.get("purpose", "")).strip()
                info["temporal_mode"] = str(manifest.get("temporal_mode", "")).strip()
                info["input_schema"] = _flatten_io_field(manifest.get("inputs") or manifest.get("input_schema"))
                info["output_schema"] = _flatten_io_field(manifest.get("outputs") or manifest.get("output_schema"))
                info["summary"] = info["purpose"]
                return info
        except Exception:
            pass

    current_list_key: str | None = None
    free_lines: list[str] = []

    for raw in doc_or_comment.splitlines():
        line = raw.strip()
        if not line:
            continue
        m_kv = re.match(r"^(unit_id|purpose|temporal_mode)\s*:\s*(.+)$", line)
        if m_kv:
            info[m_kv.group(1)] = m_kv.group(2).strip()
            current_list_key = None
            continue
        m_sec = re.match(r"^(input_schema|output_schema)\s*:\s*(.*)$", line)
        if m_sec:
            current_list_key = m_sec.group(1)
            inline_val = m_sec.group(2).strip()
            if inline_val:
                info[current_list_key].append(inline_val)
            continue
        if current_list_key and line.startswith("-"):
            info[current_list_key].append(line.lstrip("-").strip())
            continue
        current_list_key = None
        free_lines.append(line)

    info["summary"] = info["purpose"] or (free_lines[0] if free_lines else "")
    return info


def _format_arguments(args: ast.arguments) -> str:
    parts: list[str] = []
    all_pos = list(args.posonlyargs) + list(args.args)
    defaults_offset = len(all_pos) - len(args.defaults)

    for idx, arg in enumerate(all_pos):
        piece = arg.arg
        if arg.annotation:
            piece += f": {_unparse(arg.annotation)}"
        def_idx = idx - defaults_offset
        if def_idx >= 0 and def_idx < len(args.defaults):
            piece += f" = {_unparse(args.defaults[def_idx])}"
        parts.append(piece)

    if args.vararg:
        va = f"*{args.vararg.arg}"
        if args.vararg.annotation:
            va += f": {_unparse(args.vararg.annotation)}"
        parts.append(va)
    elif args.kwonlyargs:
        parts.append("*")

    for kw, kw_def in zip(args.kwonlyargs, args.kw_defaults):
        piece = kw.arg
        if kw.annotation:
            piece += f": {_unparse(kw.annotation)}"
        if kw_def is not None:
            piece += f" = {_unparse(kw_def)}"
        parts.append(piece)

    if args.kwarg:
        ka = f"**{args.kwarg.arg}"
        if args.kwarg.annotation:
            ka += f": {_unparse(args.kwarg.annotation)}"
        parts.append(ka)

    return ", ".join(parts)


def _collect_callees(fn_node: ast.AST) -> list[str]:
    callees: set[str] = set()
    for sub in ast.walk(fn_node):
        if isinstance(sub, ast.Call):
            if isinstance(sub.func, ast.Name):
                callees.add(sub.func.id)
            elif isinstance(sub.func, ast.Attribute):
                callees.add(sub.func.attr)
    return sorted(callees)


def inspect_python_file(
    unit_path: Path,
    test_path: Path | None,
    arch_meta: dict[str, str],
    rel_prefix: str = "units",
) -> dict[str, Any]:
    source = unit_path.read_text(encoding="utf-8")
    rel_unit = f"{rel_prefix}/{unit_path.name}"
    rel_test = f"tests/{test_path.name}" if test_path and test_path.exists() else ""
    total_lines = len(source.splitlines())
    layer = "lib" if rel_prefix == "lib" else "unit"

    try:
        tree = ast.parse(source, filename=str(unit_path))
    except SyntaxError as exc:
        return {
            "unit_id": arch_meta.get("unit_id", unit_path.stem),
            "layer": layer,
            "file": rel_unit,
            "test_file": rel_test,
            "language": "python",
            "line_count": total_lines,
            "purpose": arch_meta.get("contract", f"SyntaxError during AST parse: {exc}"),
            "temporal_mode": arch_meta.get("temporal_mode", "unknown"),
            "input_schema": [arch_meta["input"]] if "input" in arch_meta else [],
            "output_schema": [arch_meta["output"]] if "output" in arch_meta else [],
            "imports": [],
            "cli_flags": [],
            "classes": [],
            "functions": [],
            "test_cases": [],
            "aikiss_manifest": {},
        }

    docstring = ast.get_docstring(tree) or ""
    header = parse_structured_header(docstring)

    live_manifest: dict[str, Any] = dict(header.get("aikiss_manifest") or {})
    if ast_context is not None:
        try:
            live_manifest = ast_context.extract_manifest(source)
        except Exception:
            pass

    imports: list[str] = []
    cli_flags: list[str] = []
    classes: list[dict[str, Any]] = []
    functions: list[dict[str, Any]] = []

    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module.split(".")[0])
        elif isinstance(node, ast.ClassDef):
            bases = [_unparse(b) for b in node.bases if _unparse(b)]
            cls_doc = _first_line(ast.get_docstring(node))
            cls_start = node.lineno
            cls_end = getattr(node, "end_lineno", cls_start)
            methods: list[dict[str, Any]] = []
            init_sig = ""
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    sig = f"{item.name}({_format_arguments(item.args)})"
                    if item.returns:
                        sig += f" -> {_unparse(item.returns)}"
                    if item.name == "__init__":
                        init_sig = f"({_format_arguments(item.args)})"
                    if not item.name.startswith("_") or item.name == "__init__":
                        m_start = item.lineno
                        m_end = getattr(item, "end_lineno", m_start)
                        methods.append({
                            "name": item.name,
                            "signature": sig,
                            "doc": _first_line(ast.get_docstring(item)),
                            "lines": [m_start, m_end],
                            "calls": _collect_callees(item),
                        })
            classes.append({
                "name": node.name,
                "bases": bases,
                "init_signature": init_sig,
                "doc": cls_doc,
                "lines": [cls_start, cls_end],
                "line_count": cls_end - cls_start + 1,
                "methods": methods,
            })
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("_") and node.name != "main":
                continue
            prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else ""
            sig = f"{prefix}{node.name}({_format_arguments(node.args)})"
            if node.returns:
                sig += f" -> {_unparse(node.returns)}"
            f_start = node.lineno
            f_end = getattr(node, "end_lineno", f_start)
            functions.append({
                "name": node.name,
                "signature": sig,
                "doc": _first_line(ast.get_docstring(node)),
                "lines": [f_start, f_end],
                "line_count": f_end - f_start + 1,
                "calls": _collect_callees(node),
            })

    for sub in ast.walk(tree):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "add_argument":
            flags = [
                a.value for a in sub.args
                if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.startswith("-")
            ]
            if flags:
                cli_flags.append("/".join(flags))

    test_cases: list[str] = []
    if test_path and test_path.exists():
        try:
            t_tree = ast.parse(test_path.read_text(encoding="utf-8"))
            for node in t_tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                    test_cases.append(node.name)
        except Exception:
            pass

    std_ignore = {
        "__future__", "argparse", "json", "os", "sys", "pathlib", "re", "math",
        "typing", "datetime", "collections", "itertools", "functools", "dataclasses",
    }
    clean_imports = sorted({imp for imp in imports if imp not in std_ignore})

    in_schema = (
        _flatten_io_field(live_manifest.get("inputs"))
        or header["input_schema"]
        or ([arch_meta["input"]] if "input" in arch_meta else [])
    )
    out_schema = (
        _flatten_io_field(live_manifest.get("outputs"))
        or header["output_schema"]
        or ([arch_meta["output"]] if "output" in arch_meta else [])
    )

    return {
        "unit_id": str(live_manifest.get("unit_id") or header["unit_id"] or arch_meta.get("unit_id") or unit_path.stem),
        "layer": layer,
        "file": rel_unit,
        "test_file": rel_test,
        "language": "python",
        "line_count": total_lines,
        "purpose": str(live_manifest.get("purpose") or header["summary"] or arch_meta.get("contract") or ""),
        "temporal_mode": str(live_manifest.get("temporal_mode") or header["temporal_mode"] or arch_meta.get("temporal_mode") or "unspecified"),
        "input_schema": in_schema,
        "output_schema": out_schema,
        "imports": clean_imports,
        "cli_flags": cli_flags,
        "classes": classes,
        "functions": functions,
        "test_cases": test_cases,
        "aikiss_manifest": live_manifest,
    }


def inspect_generic_file(
    unit_path: Path,
    test_path: Path | None,
    arch_meta: dict[str, str],
    rel_prefix: str = "units",
) -> dict[str, Any]:
    text = unit_path.read_text(encoding="utf-8", errors="replace")
    rel_unit = f"{rel_prefix}/{unit_path.name}"
    rel_test = f"tests/{test_path.name}" if test_path and test_path.exists() else ""
    total_lines = len(text.splitlines())

    comment_lines: list[str] = []
    for raw in text.splitlines()[:45]:
        s = raw.strip()
        if s.startswith(("//", "#", "/*", "*")):
            comment_lines.append(re.sub(r"^(//+|#+|/\*+|\*+/|\*)\s?", "", s))
    header = parse_structured_header("\n".join(comment_lines))

    fn_matches = re.findall(r"(?m)^(?:pub\s+)?(?:async\s+)?(?:fn|function)\s+([a-zA-Z0-9_]+\s*\([^)]*\)[^{;]*)", text)
    struct_matches = re.findall(r"(?m)^(?:pub\s+)?(?:struct|class)\s+([a-zA-Z0-9_]+)", text)

    return {
        "unit_id": header["unit_id"] or arch_meta.get("unit_id", unit_path.stem),
        "layer": "lib" if rel_prefix == "lib" else "unit",
        "file": rel_unit,
        "test_file": rel_test,
        "language": unit_path.suffix.lstrip(".") or "text",
        "line_count": total_lines,
        "purpose": header["summary"] or arch_meta.get("contract", ""),
        "temporal_mode": header["temporal_mode"] or arch_meta.get("temporal_mode", "unspecified"),
        "input_schema": header["input_schema"] or ([arch_meta["input"]] if "input" in arch_meta else []),
        "output_schema": header["output_schema"] or ([arch_meta["output"]] if "output" in arch_meta else []),
        "imports": [],
        "cli_flags": sorted(set(re.findall(r"--[a-zA-Z0-9_-]+", text))),
        "classes": [{"name": s, "bases": [], "init_signature": "", "doc": "", "line_count": 0, "methods": []} for s in struct_matches],
        "functions": [{"name": f.split("(")[0].strip(), "signature": f.strip(), "doc": "", "line_count": 0, "calls": []} for f in fn_matches],
        "test_cases": [],
        "aikiss_manifest": header.get("aikiss_manifest", {}),
    }


def inspect_unit_file(
    unit_path: Path,
    test_path: Path | None,
    arch_meta: dict[str, str],
    rel_prefix: str = "units",
) -> dict[str, Any]:
    if unit_path.suffix == ".py":
        return inspect_python_file(unit_path, test_path, arch_meta, rel_prefix=rel_prefix)
    return inspect_generic_file(unit_path, test_path, arch_meta, rel_prefix=rel_prefix)


def _render_spec_entries(entries: list[dict[str, Any]], heading_prefix: str = "Unit") -> list[str]:
    lines: list[str] = []
    for u in entries:
        lines.append(f"## {heading_prefix}: `{u['unit_id']}` (`{u['file']}` — `{u.get('line_count', 0)}L`)")
        lines.append(f"- **Purpose:** {u['purpose'] or 'N/A'}")
        lines.append(f"- **Temporal Mode:** `{u['temporal_mode']}`")
        if u["test_file"]:
            tc_note = f" (`{', '.join(u['test_cases'])}`)" if u["test_cases"] else ""
            lines.append(f"- **Test Suite:** `{u['test_file']}`{tc_note}")
        if u["cli_flags"]:
            lines.append(f"- **CLI Flags:** `{', '.join(u['cli_flags'])}`")
        if u["imports"]:
            lines.append(f"- **Dependencies:** `{', '.join(u['imports'])}`")
        if u["input_schema"]:
            lines.append(f"- **Input Schema:** {', '.join(f'`{s}`' for s in u['input_schema'])}")
        if u["output_schema"]:
            lines.append(f"- **Output Schema:** {', '.join(f'`{s}`' for s in u['output_schema'])}")

        if u["classes"]:
            lines.append("")
            lines.append("### Classes")
            for cls in u["classes"]:
                bases = f"({', '.join(cls['bases'])})" if cls["bases"] else cls["init_signature"]
                size_tag = f" [`{cls['line_count']}L`]" if cls.get("line_count") else ""
                doc_part = f" — {cls['doc']}" if cls["doc"] else ""
                lines.append(f"- **`class {cls['name']}{bases}`**{size_tag}{doc_part}")
                for m in cls["methods"]:
                    m_doc = f": {m['doc']}" if m["doc"] else ""
                    calls_tag = f" *(calls: `{', '.join(m['calls'][:6])}`)*" if m.get("calls") else ""
                    lines.append(f"  - `{m['signature']}`{m_doc}{calls_tag}")

        if u["functions"]:
            lines.append("")
            lines.append("### Functions")
            for fn in u["functions"]:
                size_tag = f" [`{fn['line_count']}L`]" if fn.get("line_count") else ""
                f_doc = f" — {fn['doc']}" if fn["doc"] else ""
                calls_tag = f" *(calls: `{', '.join(fn['calls'][:6])}`)*" if fn.get("calls") else ""
                lines.append(f"- **`{fn['signature']}`**{size_tag}{f_doc}{calls_tag}")

        lines.append("")
    return lines


def render_bundle_spec(
    bundle_name: str,
    unit_specs: list[dict[str, Any]],
    lib_specs: list[dict[str, Any]] | None = None,
) -> str:
    libs = lib_specs or []
    lines: list[str] = [
        f"# SPEC: {bundle_name}",
        "",
        f"> Auto-generated `<aikiss>` AST & contract specification (`{len(unit_specs)}` unit(s), `{len(libs)}` `lib/` module(s)).",
        "",
    ]
    if libs:
        lines.extend(_render_spec_entries(libs, heading_prefix="Library"))
    lines.extend(_render_spec_entries(unit_specs, heading_prefix="Unit"))
    return "\n".join(lines).strip() + "\n"


def build_index_records(
    bundle_name: str,
    unit_specs: list[dict[str, Any]],
    lib_specs: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for u in (lib_specs or []) + unit_specs:
        is_lib = u.get("layer") == "lib" or str(u.get("file", "")).startswith("lib/")
        records.append({
            "bundle": bundle_name,
            "unit_id": u["unit_id"],
            "kind": "module" if is_lib else "script",
            "symbol": u["unit_id"],
            "signature": f"{u['file']} {' '.join(u['cli_flags'])}".strip(),
            "file": u["file"],
            "test_file": u["test_file"],
            "line_count": u.get("line_count", 0),
            "temporal_mode": u["temporal_mode"],
            "purpose": u["purpose"],
            "input_schema": u["input_schema"],
            "output_schema": u["output_schema"],
        })
        for cls in u["classes"]:
            method_names = [m["name"] for m in cls["methods"]]
            all_calls = sorted({c for m in cls["methods"] for c in m.get("calls", [])})
            records.append({
                "bundle": bundle_name,
                "unit_id": u["unit_id"],
                "kind": "class",
                "symbol": cls["name"],
                "signature": f"class {cls['name']}{cls['init_signature']} (methods: {', '.join(method_names)})",
                "methods": method_names,
                "calls": all_calls,
                "line_count": cls.get("line_count", 0),
                "file": u["file"],
                "test_file": u["test_file"],
                "temporal_mode": u["temporal_mode"],
                "purpose": cls["doc"] or u["purpose"],
                "input_schema": u["input_schema"],
                "output_schema": u["output_schema"],
            })
        for fn in u["functions"]:
            records.append({
                "bundle": bundle_name,
                "unit_id": u["unit_id"],
                "kind": "function",
                "symbol": fn["name"],
                "signature": fn["signature"],
                "calls": fn.get("calls", []),
                "line_count": fn.get("line_count", 0),
                "file": u["file"],
                "test_file": u["test_file"],
                "temporal_mode": u["temporal_mode"],
                "purpose": fn["doc"] or u["purpose"],
                "input_schema": u["input_schema"],
                "output_schema": u["output_schema"],
            })
    return records


def append_uncategorized_tree_entries(vault_dir: Path, bundle_name: str, entries: list[dict[str, Any]]) -> None:
    tree_path = vault_dir / "TREE.md"
    ensure_vault(vault_dir)
    tree_text = tree_path.read_text(encoding="utf-8")

    new_nodes: list[str] = []
    for u in entries:
        ref = f"{bundle_name}/{u['file']}"
        if ref in tree_text:
            continue
        in_str = ", ".join(u["input_schema"][:3]) or "see SPEC.md"
        out_str = ", ".join(u["output_schema"][:3]) or "see SPEC.md"
        cls_names = [c["name"] for c in u["classes"]]
        line_tag = f" | lines: `{u.get('line_count', 0)}L`" if u.get("line_count") else ""
        node_lines = [
            f"- **{u['unit_id']}** [`{ref}`]",
            f"  - mode: `{u['temporal_mode']}`{line_tag} | in: `{in_str}` | out: `{out_str}`",
        ]
        if cls_names:
            node_lines.append(f"  - classes: `{', '.join(cls_names)}`")
        node_lines.append(f"  - summary: {u['purpose'] or 'Verified pipeline component.'}")
        new_nodes.append("\n".join(node_lines))

    if not new_nodes:
        return

    addition = "\n".join(new_nodes) + "\n"
    if "## uncategorized/" in tree_text:
        tree_text = tree_text.rstrip() + "\n" + addition
    else:
        tree_text = tree_text.rstrip() + "\n\n## uncategorized/\n" + addition
    tree_path.write_text(tree_text, encoding="utf-8")


def archive_handoff(root: Path, vault_dir: Path, explicit_slug: str = "") -> dict[str, Any]:
    ensure_vault(vault_dir)
    lib_dir = root / "lib"
    units_dir = root / "units"
    tests_dir = root / "tests"
    arch_path = root / "ARCH.md"
    handoff_path = root / "handoff" / "HANDOFF.md"
    goal_path = root / "brief" / "goal.md"

    arch_units = {u["unit_id"]: u for u in parse_arch_units(arch_path)}
    verified_ids = [uid for uid, meta in arch_units.items() if meta.get("status", "").lower() == "verified"]

    candidate_files: list[Path] = []
    if units_dir.exists():
        all_unit_files = sorted(
            f for f in units_dir.iterdir()
            if f.is_file() and not f.name.startswith(".") and f.name != "__init__.py"
        )
        if verified_ids:
            verified_set = set(verified_ids)
            candidate_files = [f for f in all_unit_files if f.stem in verified_set]
        else:
            candidate_files = all_unit_files

    lib_files: list[Path] = []
    if lib_dir.exists():
        lib_files = sorted(
            f for f in lib_dir.iterdir()
            if f.is_file() and not f.name.startswith(".") and f.name != "__init__.py"
        )

    if not candidate_files and not lib_files:
        return {"status": "empty", "message": "No verified units or lib modules found to archive."}

    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    slug = infer_project_slug(root, explicit_slug)
    bundle_name = f"{ts}_{slug}"
    bundle_dir = vault_dir / "bundles" / bundle_name
    (bundle_dir / "units").mkdir(parents=True, exist_ok=True)
    (bundle_dir / "tests").mkdir(parents=True, exist_ok=True)
    if lib_files:
        (bundle_dir / "lib").mkdir(parents=True, exist_ok=True)

    if arch_path.exists():
        shutil.copy2(arch_path, bundle_dir / "ARCH.md")
    if handoff_path.exists():
        shutil.copy2(handoff_path, bundle_dir / "HANDOFF.md")
    if goal_path.exists():
        shutil.copy2(goal_path, bundle_dir / "GOAL.md")

    lib_specs: list[dict[str, Any]] = []
    for l_file in lib_files:
        dst_l = bundle_dir / "lib" / l_file.name
        shutil.copy2(l_file, dst_l)
        lib_specs.append(inspect_unit_file(dst_l, None, {"unit_id": l_file.stem}, rel_prefix="lib"))

    unit_specs: list[dict[str, Any]] = []
    for u_file in candidate_files:
        dst_u = bundle_dir / "units" / u_file.name
        shutil.copy2(u_file, dst_u)

        matched_test: Path | None = None
        if tests_dir.exists():
            for t_file in sorted(tests_dir.iterdir()):
                if t_file.is_file() and t_file.stem == f"test_{u_file.stem}":
                    matched_test = bundle_dir / "tests" / t_file.name
                    shutil.copy2(t_file, matched_test)
                    break

        meta = arch_units.get(u_file.stem, {"unit_id": u_file.stem})
        unit_specs.append(inspect_unit_file(dst_u, matched_test, meta, rel_prefix="units"))

    spec_md = render_bundle_spec(bundle_name, unit_specs, lib_specs=lib_specs)
    (bundle_dir / "SPEC.md").write_text(spec_md, encoding="utf-8")

    records = build_index_records(bundle_name, unit_specs, lib_specs=lib_specs)
    index_path = vault_dir / "INDEX.jsonl"
    existing_lines = [
        ln for ln in index_path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and json.loads(ln).get("bundle") != bundle_name
    ]
    new_lines = [json.dumps(r, ensure_ascii=False) for r in records]
    index_path.write_text(
        "\n".join(existing_lines + new_lines).strip() + ("\n" if existing_lines or new_lines else ""),
        encoding="utf-8",
    )

    append_uncategorized_tree_entries(vault_dir, bundle_name, lib_specs + unit_specs)

    return {
        "status": "archived",
        "bundle": bundle_name,
        "bundle_dir": str(bundle_dir.relative_to(root)) if bundle_dir.is_relative_to(root) else str(bundle_dir),
        "units_archived": len(unit_specs),
        "lib_modules_archived": len(lib_specs),
        "symbols_indexed": len(records),
    }


def rebuild_index(vault_dir: Path) -> dict[str, Any]:
    ensure_vault(vault_dir)
    bundles_root = vault_dir / "bundles"
    all_records: list[dict[str, Any]] = []
    bundle_count = 0

    for b_dir in sorted(bundles_root.iterdir()):
        if not b_dir.is_dir():
            continue
        l_dir = b_dir / "lib"
        u_dir = b_dir / "units"
        t_dir = b_dir / "tests"
        if not u_dir.exists() and not l_dir.exists():
            continue

        arch_units = {u["unit_id"]: u for u in parse_arch_units(b_dir / "ARCH.md")}
        lib_specs: list[dict[str, Any]] = []
        if l_dir.exists():
            for l_file in sorted(f for f in l_dir.iterdir() if f.is_file() and not f.name.startswith(".") and f.name != "__init__.py"):
                lib_specs.append(inspect_unit_file(l_file, None, {"unit_id": l_file.stem}, rel_prefix="lib"))

        unit_specs: list[dict[str, Any]] = []
        if u_dir.exists():
            for u_file in sorted(f for f in u_dir.iterdir() if f.is_file() and not f.name.startswith(".") and f.name != "__init__.py"):
                matched_test: Path | None = None
                if t_dir.exists():
                    for tf in sorted(t_dir.iterdir()):
                        if tf.is_file() and tf.stem == f"test_{u_file.stem}":
                            matched_test = tf
                            break
                meta = arch_units.get(u_file.stem, {"unit_id": u_file.stem})
                unit_specs.append(inspect_unit_file(u_file, matched_test, meta, rel_prefix="units"))

        if unit_specs or lib_specs:
            bundle_count += 1
            (b_dir / "SPEC.md").write_text(render_bundle_spec(b_dir.name, unit_specs, lib_specs=lib_specs), encoding="utf-8")
            all_records.extend(build_index_records(b_dir.name, unit_specs, lib_specs=lib_specs))
            append_uncategorized_tree_entries(vault_dir, b_dir.name, lib_specs + unit_specs)

    index_path = vault_dir / "INDEX.jsonl"
    index_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in all_records) + ("\n" if all_records else ""),
        encoding="utf-8",
    )
    return {"status": "rebuilt", "bundles": bundle_count, "symbols_indexed": len(all_records)}


def search_vault(
    vault_dir: Path,
    query: str = "",
    kind: str = "",
    temporal_mode: str = "",
    limit: int = 12,
) -> list[dict[str, Any]]:
    index_path = vault_dir / "INDEX.jsonl"
    if not index_path.exists():
        return []

    terms = [t.lower() for t in re.split(r"\W+", query.strip()) if t]
    scored: list[tuple[int, dict[str, Any]]] = []

    for raw in index_path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        rec = json.loads(raw)
        if kind and rec.get("kind") != kind:
            continue
        if temporal_mode and rec.get("temporal_mode") != temporal_mode:
            continue

        if not terms:
            scored.append((1, rec))
            continue

        sym = rec.get("symbol", "").lower()
        purpose = rec.get("purpose", "").lower()
        sig = rec.get("signature", "").lower()
        methods_str = " ".join(rec.get("methods", []) + rec.get("calls", [])).lower()
        schemas = " ".join(rec.get("input_schema", []) + rec.get("output_schema", [])).lower()
        bundle = rec.get("bundle", "").lower()

        score = 0
        for t in terms:
            if t == sym:
                score += 10
            elif t in sym:
                score += 6
            if t in purpose:
                score += 4
            if t in schemas:
                score += 3
            if t in methods_str:
                score += 3
            if t in sig or t in bundle:
                score += 2
        if score > 0:
            scored.append((score, rec))

    scored.sort(key=lambda pair: (-pair[0], pair[1].get("bundle", "")), reverse=False)
    return [r for _, r in scored[:limit]]


def inspect_target(vault_dir: Path, target: str, include_code: bool = False) -> str:
    """Inspects a bundle's SPEC.md or a specific `<bundle>/[units|lib/]<id>` section (plus optional source & test)."""
    parts = target.strip().strip("/").split("/")
    bundle_name = parts[0]
    layer_hint = ""
    unit_filter = ""

    if len(parts) == 2:
        unit_filter = parts[1].replace(".py", "")
    elif len(parts) >= 3 and parts[1] in {"units", "lib"}:
        layer_hint = parts[1]
        unit_filter = Path(parts[2]).stem

    bundle_dir = vault_dir / "bundles" / bundle_name
    spec_path = bundle_dir / "SPEC.md"
    if not spec_path.exists():
        return f"Bundle spec not found: {spec_path}"

    spec_text = spec_path.read_text(encoding="utf-8")
    if not unit_filter:
        return spec_text

    sections = re.split(r"(?m)^##\s+(?:Unit|Library):\s*", spec_text)
    matched_section = ""
    for sec in sections[1:]:
        header_line = sec.splitlines()[0] if sec.splitlines() else ""
        if f"`{unit_filter}`" in header_line or header_line.startswith(unit_filter):
            heading_label = "Library" if f"`lib/{unit_filter}.py" in header_line else "Unit"
            matched_section = f"## {heading_label}: " + sec.strip()
            break

    out_parts = [matched_section or f"Unit/Module `{unit_filter}` not found in {spec_path}."]
    if include_code:
        search_dirs = [layer_hint] if layer_hint else ["lib", "units"]
        for subdir in search_dirs:
            d_path = bundle_dir / subdir
            if d_path.exists():
                for u_file in sorted(d_path.glob(f"{unit_filter}.*")):
                    out_parts.append(f"\n### Source: `{bundle_name}/{subdir}/{u_file.name}`\n```python\n{u_file.read_text(encoding='utf-8').rstrip()}\n```")
        if (bundle_dir / "tests").exists():
            for t_file in sorted((bundle_dir / "tests").glob(f"test_{unit_filter}.*")):
                out_parts.append(f"\n### Test: `{bundle_name}/tests/{t_file.name}`\n```python\n{t_file.read_text(encoding='utf-8').rstrip()}\n```")

    return "\n\n".join(out_parts).strip() + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="AIKISS: WORKSPACE Vault Packager, Spec Generator & Search CLI")
    parser.add_argument("--vault-dir", default=str(DEFAULT_VAULT_DIR), help="Path to vault directory")
    sub = parser.add_subparsers(dest="command", required=True)

    p_arch = sub.add_parser("archive", help="Archive verified units/lib/tests from current workspace into vault")
    p_arch.add_argument("--root", default=str(ROOT), help="Workspace root directory")
    p_arch.add_argument("--slug", default="", help="Optional project slug for bundle folder name")

    p_reb = sub.add_parser("rebuild-index", help="Regenerate SPEC.md and INDEX.jsonl across all vault bundles")

    p_tree = sub.add_parser("tree", help="Print vault/TREE.md")

    p_srch = sub.add_parser("search", help="Search scripts, lib modules, classes, and functions in vault/INDEX.jsonl")
    p_srch.add_argument("query", nargs="?", default="", help="Search keywords")
    p_srch.add_argument("--kind", choices=["script", "module", "class", "function"], default="", help="Filter by symbol kind")
    p_srch.add_argument("--mode", default="", help="Filter by temporal_mode")
    p_srch.add_argument("--limit", type=int, default=12, help="Max results")
    p_srch.add_argument("--json", action="store_true", help="Emit JSON output")

    p_insp = sub.add_parser("inspect", help="Inspect SPEC.md for <bundle> or <bundle>/<unit_or_lib>")
    p_insp.add_argument("target", help="<bundle> or <bundle>/[lib/]<unit_id>")
    p_insp.add_argument("--code", action="store_true", help="Include full source and test files")

    args = parser.parse_args()
    vault_dir = Path(args.vault_dir).resolve()

    if args.command == "archive":
        res = archive_handoff(Path(args.root).resolve(), vault_dir, explicit_slug=args.slug)
        print(json.dumps(res))
    elif args.command == "rebuild-index":
        res = rebuild_index(vault_dir)
        print(json.dumps(res))
    elif args.command == "tree":
        ensure_vault(vault_dir)
        print((vault_dir / "TREE.md").read_text(encoding="utf-8"), end="")
    elif args.command == "search":
        hits = search_vault(vault_dir, query=args.query, kind=args.kind, temporal_mode=args.mode, limit=args.limit)
        if args.json:
            print(json.dumps(hits, indent=2))
        elif not hits:
            print("No matching vault entries found.")
        else:
            for h in hits:
                lines_tag = f", {h['line_count']}L" if h.get("line_count") else ""
                print(f"[{h['kind']}] {h['symbol']} — {h['bundle']}/{h['file']} ({h['temporal_mode']}{lines_tag})")
                print(f"    sig : {h['signature']}")
                if h["purpose"]:
                    print(f"    desc: {h['purpose']}")
    elif args.command == "inspect":
        print(inspect_target(vault_dir, args.target, include_code=args.code))


if __name__ == "__main__":
    main()