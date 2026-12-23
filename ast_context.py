#!/usr/bin/env python3
"""
<aikiss>
{
  "unit_id": "ast_context",
  "purpose": "Deterministic AST symbol manifest generator, line-budget gate, failure localizer, and symbol patcher.",
  "temporal_mode": "stateless",
  "inputs": {"file": "path/to/module.py", "traceback": "optional stderr", "fault_symbols": "optional list"},
  "outputs": {"stdout": "Single-line JSON telemetry with manifest, size check, or minimal failure slice"}
}
</aikiss>
"""
# AIKISS: WORKSPACE by Milan Kazarka (milan.kazarka.office@gmail.com | https://aikiss.dev)

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any

MANIFEST_RE = re.compile(r"<aikiss>\s*(\{.*?\})\s*</aikiss>", re.DOTALL)
TB_FRAME_RE = re.compile(r'File "([^"]+)", line (\d+)')
PYTEST_FRAME_RE = re.compile(r"(?m)^\s*(?:\[(?:out|err)\]\s*)?([^\s:]+\.py):(\d+):")


def _format_sig(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"({ast.unparse(node.args)}){ret}"


def _collect_calls(node: ast.AST, known: set[str]) -> list[str]:
    calls: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            fn = child.func
            if isinstance(fn, ast.Name) and fn.id in known:
                calls.add(fn.id)
            elif isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
                if fn.value.id == "self":
                    calls.add(fn.attr)
                elif f"{fn.value.id}.{fn.attr}" in known:
                    calls.add(f"{fn.value.id}.{fn.attr}")
    return sorted(calls)


def _extract_existing_meta(tree: ast.Module) -> dict[str, Any]:
    match = MANIFEST_RE.search(ast.get_docstring(tree, clean=False) or "")
    if not match:
        return {}
    try:
        data = json.loads(match.group(1))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def extract_manifest(source: str) -> dict[str, Any]:
    """Parse Python source and build an up-to-date <aikiss> symbol manifest."""
    tree = ast.parse(source)
    meta = _extract_existing_meta(tree)
    known: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            known.add(node.name)
        elif isinstance(node, ast.ClassDef):
            known.add(node.name)
            known.update(f"{node.name}.{m.name}" for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)))

    classes: dict[str, Any] = {}
    functions: dict[str, Any] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = {
                m.name: {"lines": [m.lineno, m.end_lineno], "sig": _format_sig(m), "calls": _collect_calls(m, known)}
                for m in node.body
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            doc = (ast.get_docstring(node) or "").splitlines()
            entry: dict[str, Any] = {"lines": [node.lineno, node.end_lineno], "methods": methods}
            if doc:
                entry["purpose"] = doc[0].strip()
            classes[node.name] = entry
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = (ast.get_docstring(node) or "").splitlines()
            entry = {"lines": [node.lineno, node.end_lineno], "sig": _format_sig(node), "calls": _collect_calls(node, known)}
            if doc:
                entry["purpose"] = doc[0].strip()
            functions[node.name] = entry

    meta["symbols"] = {"classes": classes, "functions": functions}
    return meta


def sync_manifest_header(source: str, extra_meta: dict[str, Any] | None = None) -> str:
    """Inject or update the <aikiss> JSON manifest in the top module docstring."""
    manifest = extract_manifest(source)
    if extra_meta:
        manifest.update({k: v for k, v in extra_meta.items() if k != "symbols"})

    def _render(src: str, data: dict[str, Any]) -> str:
        block = f"<aikiss>\n{json.dumps(data, indent=2)}\n</aikiss>"
        tree = ast.parse(src)
        lines = src.splitlines(keepends=True)
        if tree.body and isinstance(tree.body[0], ast.Expr) and isinstance(tree.body[0].value, ast.Constant) and isinstance(tree.body[0].value.value, str):
            doc_node = tree.body[0]
            raw_doc = ast.get_docstring(tree, clean=False) or ""
            updated_doc = MANIFEST_RE.sub(block, raw_doc) if MANIFEST_RE.search(raw_doc) else f"{block}\n{raw_doc}".strip()
            return "".join(lines[: doc_node.lineno - 1]) + f'"""\n{updated_doc}\n"""\n' + "".join(lines[doc_node.end_lineno :])
        idx = 0
        while idx < len(lines) and (lines[idx].startswith("#!") or "coding" in lines[idx]):
            idx += 1
        return "".join(lines[:idx]) + f'"""\n{block}\n"""\n' + "".join(lines[idx:])

    first_pass = _render(source, manifest)
    refreshed = extract_manifest(first_pass)
    refreshed.update({k: v for k, v in manifest.items() if k != "symbols"})
    return _render(first_pass, refreshed)


def _count_manifest_lines(source: str) -> int:
    """Returns line span occupied by the top <aikiss> manifest docstring, or 0."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return 0
    if (
        tree.body
        and isinstance(tree.body[0], ast.Expr)
        and isinstance(tree.body[0].value, ast.Constant)
        and isinstance(tree.body[0].value.value, str)
        and MANIFEST_RE.search(tree.body[0].value.value)
        and tree.body[0].end_lineno
    ):
        return tree.body[0].end_lineno - tree.body[0].lineno + 1
    return 0


def check_size_limits(
    source: str,
    file_path: str = "<memory>",
    max_file_lines: int = 300,
    max_class_lines: int = 250,
    grace_lines: int = 0,
) -> dict[str, Any]:
    """Enforce AIKISS file and class line budgets with optional economic grace band."""
    total_lines = len(source.splitlines())
    manifest_lines = _count_manifest_lines(source) if grace_lines > 0 else 0
    effective_lines = max(0, total_lines - manifest_lines)
    hard_file_limit = max_file_lines + max(0, grace_lines)
    hard_class_limit = max_class_lines + max(0, grace_lines // 2)

    violations: list[dict[str, Any]] = []
    if effective_lines > hard_file_limit:
        violations.append({
            "kind": "file",
            "name": Path(file_path).name,
            "lines": effective_lines,
            "limit": max_file_lines,
            "directive": f"Split {Path(file_path).name} ({effective_lines} code lines > {max_file_lines}) into helper modules.",
        })
    for node in ast.parse(source).body:
        if isinstance(node, ast.ClassDef) and node.end_lineno:
            cls_len = node.end_lineno - node.lineno + 1
            if cls_len > hard_class_limit:
                violations.append({
                    "kind": "class",
                    "name": node.name,
                    "lines": cls_len,
                    "limit": max_class_lines,
                    "directive": f"Class '{node.name}' is {cls_len} lines (max {max_class_lines}). Extract sub-components.",
                })

    soft_overage = max(0, effective_lines - max_file_lines)
    return {
        "passed": not violations,
        "status": "ok" if not violations else "needs_split",
        "file": file_path,
        "total_lines": total_lines,
        "effective_lines": effective_lines,
        "soft_overage": soft_overage,
        "violations": violations,
    }


def _symbol_lookup(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    syms = manifest.get("symbols", {})
    for cls_name, cls_info in syms.get("classes", {}).items():
        lookup[cls_name] = {"lines": cls_info["lines"], "sig": f"class {cls_name}", "calls": []}
        for m_name, m_info in cls_info.get("methods", {}).items():
            lookup[f"{cls_name}.{m_name}"] = m_info
    lookup.update(syms.get("functions", {}))
    return lookup


def localize_failure(
    source: str, file_path: str, traceback_text: str = "", fault_symbols: list[str] | None = None
) -> dict[str, Any]:
    """Extract only failing symbol(s), imports, manifest, and 1-hop callee signatures."""
    manifest = extract_manifest(source)
    lookup = _symbol_lookup(manifest)
    lines = source.splitlines()
    targets: list[str] = []

    for raw in fault_symbols or []:
        sym = raw.split("::")[-1].strip()
        if sym in lookup and sym not in targets:
            targets.append(sym)

    norm_target = file_path.replace("\\", "/")
    base_name = Path(norm_target).name
    raw_frames = TB_FRAME_RE.findall(traceback_text) + PYTEST_FRAME_RE.findall(traceback_text)
    for tb_file, tb_line in raw_frames:
        norm_tb = tb_file.replace("\\", "/")
        is_match = (
            norm_tb == norm_target
            or norm_tb.endswith("/" + norm_target)
            or ("/" not in norm_tb and Path(norm_tb).name == base_name)
        )
        if is_match:
            ln = int(tb_line)
            matches = [(end - start, name) for name, info in lookup.items() for start, end in [info["lines"]] if start <= ln <= end]
            if matches:
                best = min(matches)[1]
                if best not in targets:
                    targets.append(best)

    import_lines = [
        ln
        for node in ast.parse(source).body
        if isinstance(node, (ast.Import, ast.ImportFrom)) and node.end_lineno
        for ln in lines[node.lineno - 1 : node.end_lineno]
    ]
    blocks, callee_sigs = [], {}
    for name in targets:
        start, end = lookup[name]["lines"]
        blocks.append({"symbol": name, "lines": [start, end], "code": "\n".join(lines[start - 1 : end])})
        prefix = name.split(".")[0] if "." in name else ""
        for callee in lookup[name].get("calls", []):
            resolved = f"{prefix}.{callee}" if prefix and f"{prefix}.{callee}" in lookup else callee
            if resolved in lookup and resolved not in targets:
                callee_sigs[resolved] = f"def {resolved.split('.')[-1]}{lookup[resolved].get('sig', '()')}"

    sections = [
        f"FILE: {file_path}",
        f"MANIFEST: {json.dumps(manifest, separators=(',', ':'))}",
        "IMPORTS:\n" + ("\n".join(import_lines) or "# none"),
    ]
    if callee_sigs:
        sections.append("CALLEE_SIGNATURES:\n" + "\n".join(f"  {k}: {v}" for k, v in callee_sigs.items()))
    sections.extend(f"TARGET_SYMBOL {b['symbol']} (lines {b['lines'][0]}-{b['lines'][1]}):\n{b['code']}" for b in blocks)

    prompt_slice = "\n\n".join(sections)
    full_tok, slice_tok = max(1, len(source) // 4), max(1, len(prompt_slice) // 4)
    return {
        "file": file_path,
        "localized": bool(blocks),
        "target_symbols": [b["symbol"] for b in blocks],
        "callee_signatures": callee_sigs,
        "target_blocks": blocks,
        "prompt_slice": prompt_slice,
        "full_file_tokens_est": full_tok,
        "slice_tokens_est": slice_tok,
        "token_savings_pct": round(max(0.0, (1.0 - slice_tok / full_tok) * 100.0), 1),
    }


def patch_symbol(source: str, symbol_name: str, new_code: str) -> str:
    """Splice updated symbol code into source, verify AST syntax, and refresh manifest."""
    lookup = _symbol_lookup(extract_manifest(source))
    clean_name = symbol_name.split("::")[-1].strip()
    if clean_name not in lookup:
        raise KeyError(f"Symbol '{clean_name}' not found in manifest.")
    start, end = lookup[clean_name]["lines"]
    lines = source.splitlines(keepends=True)
    orig_indent = len(lines[start - 1]) - len(lines[start - 1].lstrip(" "))
    patch_lines = new_code.strip("\n").splitlines()
    first_indent = len(patch_lines[0]) - len(patch_lines[0].lstrip(" ")) if patch_lines else 0
    pad = " " * orig_indent if (orig_indent > 0 and first_indent == 0) else ""
    indented = [(pad + ln if ln.strip() else ln) + "\n" for ln in patch_lines]
    patched = "".join(lines[: start - 1]) + "".join(indented) + "".join(lines[end:])
    ast.parse(patched)
    return sync_manifest_header(patched)


def main() -> None:
    p = argparse.ArgumentParser(description="AIKISS AST manifest, size gate, and fault localizer.")
    p.add_argument("--action", required=True, choices=["manifest", "sync", "check", "localize", "patch"])
    p.add_argument("--file", required=True)
    p.add_argument("--max-file-lines", type=int, default=300)
    p.add_argument("--max-class-lines", type=int, default=250)
    p.add_argument("--grace-lines", type=int, default=0)
    p.add_argument("--traceback-file")
    p.add_argument("--symbols")
    p.add_argument("--patch-file")
    args = p.parse_args()

    target = Path(args.file)
    if not target.exists():
        print(f"ERROR: File not found: {target}", file=sys.stderr)
        sys.exit(1)

    src = target.read_text(encoding="utf-8")
    if args.action == "manifest":
        result = extract_manifest(src)
    elif args.action == "sync":
        updated = sync_manifest_header(src)
        target.write_text(updated, encoding="utf-8")
        result = {"unit_id": "ast_context", "status": "synced", "file": str(target), "manifest": extract_manifest(updated)}
    elif args.action == "check":
        result = check_size_limits(src, str(target), args.max_file_lines, args.max_class_lines, args.grace_lines)
    elif args.action == "localize":
        tb = Path(args.traceback_file).read_text(encoding="utf-8") if args.traceback_file else ""
        syms = [s.strip() for s in args.symbols.split(",") if s.strip()] if args.symbols else None
        result = localize_failure(src, str(target), tb, syms)
    else:
        if not args.symbols or not args.patch_file:
            print("ERROR: --symbols and --patch-file are required for --action patch", file=sys.stderr)
            sys.exit(2)
        sym = args.symbols.split(",")[0]
        updated = patch_symbol(src, sym, Path(args.patch_file).read_text(encoding="utf-8"))
        target.write_text(updated, encoding="utf-8")
        result = {"unit_id": "ast_context", "status": "patched", "file": str(target), "symbol": sym}

    print(json.dumps(result))
    if args.action == "check" and not result["passed"]:
        sys.exit(2)


if __name__ == "__main__":
    main()