# PRIMER.md — AIKISS: WORKSPACE Runtime & Agent Protocol
Author: Milan Kazarka (`milan.kazarka.office@gmail.com` | `linkedin.com/in/milankazarka`)  
Architecture: [AIKISS](https://aikiss.dev) — *Artificial Intelligence Keep It Small and Simple*

---

## 1. Core AIKISS Laws
1. **Component-First Separation (`lib/` vs `units/`):**
   - **`lib/<module>.py`:** Reusable typed classes, dataclasses, mathematical kernels, parsers, and pure domain helpers. Importable across units via `from lib.<module> import ...`.
   - **`units/<unit_id>.py`:** Thin, single-responsibility CLI pipeline stages that delegate domain logic to `lib/` and handle `--input`/`--output` CLI arguments and telemetry.
2. **Strict Line Budgets (Token & Complexity Guardrail):**
   - **Maximum 300 lines per file** (`max_file_lines: 300`) across `lib/`, `units/`, and `tests/`.
   - **Maximum 250 lines per class** (`max_class_lines: 250`).
   - Any file or class exceeding these limits is rejected deterministically with `status: needs_split` before tests run.
3. **Self-Describing `<aikiss>` Headers:** Every Python file in `lib/`, `units/`, and `tests/` MUST begin with a module docstring containing a valid JSON `<aikiss>...</aikiss>` manifest (`unit_id`, `purpose`, `temporal_mode`, `inputs`, `outputs`). The runtime automatically populates and refreshes the `"symbols"` AST map (`classes`, `methods`, `functions`, `lines`, `calls`).
4. **Standard Unix CLI & Telemetry Contract (`units/<unit_id>.py`):**
   - Accept `--input` and `--output` via `argparse` (plus any declared auxiliary flags).
   - Stream human-readable progress (`[1/N] ...`) to `stderr` only.
   - Print **exactly one** valid JSON telemetry object (`unit_id`, `rows_in`, `rows_out`, `null_counts`, `summary`) as the final line of `stdout`.

---

## 2. File & Surgical Patch Emission Protocol
When creating or replacing a complete file, emit:
````text
```file:lib/<module>.py
<complete library module contents>
```

```file:units/<unit_id>.py
<complete thin CLI unit contents>
```
````

When in **Surgical Patch Mode** (`failed_test` or `qa_rejected` with localized failure slices), emit ONLY the patched function(s) or method(s) using:
````text
```patch:lib/<module>.py::<ClassName.method_or_function>
def method_or_function(...):
    ...
```

```patch:units/<unit_id>.py::<function_or_method>
def function_or_method(...):
    ...
```
````
*(If a structural change requires adding imports or extracting classes into `lib/`, emit complete `file:...` blocks instead.)*

---

## 3. Blackboard State Machine (`ARCH.md`)
Each unit in `ARCH.md` uses a `### UNIT: <unit_id>` heading with `- key: value` metadata fields:
- `planned` -> **PO** decomposes into atomic units and shared `lib/` modules within the 250-line class / 300-line file budget (`ready_for_dev`).
- `ready_for_dev` -> **Coder** writes `lib/<module>.py` + `units/<unit_id>.py` (Pass 1) and `tests/test_<unit_id>.py` (Pass 2) (`ready_for_test`).
- `ready_for_test` -> **Runner** syncs `<aikiss>` manifests, checks line budgets across `lib/` and `units/` (`needs_split` on violation), runs `pytest -v`, and executes the unit CLI (`ready_for_qa` or `failed_test`).
- `needs_split` -> **Coder** extracts oversized classes/functions into `lib/<module>.py` so all files/classes comply with budgets (`ready_for_test`).
- `failed_test` / `qa_rejected` -> **Coder** applies surgical symbol patches to `lib/` or `units/` (or full-file rewrite) (`ready_for_test`).
- `ready_for_qa` -> **QA** audits `units/`, referenced `lib/` modules, tests, and telemetry (`verified` or `qa_rejected`).

---

## 4. Role-Specific Directives
- **LIBRARIAN:** Surface reusable `vault/` units, `lib/` modules, and classes in `VAULT_SHORTLIST.md` before planning, and organize archived bundles into domain categories in `vault/TREE.md` after handoff.
- **ANNA:** Design clean DAGs in `ARCH.md` referencing `VAULT_SHORTLIST.md` (`vault_ref`, `reuse_mode`, `adaptation_notes`), separate shared domain logic into `lib/`, and compile `handoff/HANDOFF.md` upon completion.
- **PO:** Scope every `planned` stage so no generated file exceeds 300 lines and no class exceeds 250 lines. Extract shared logic to `lib/` or split heavy stages into sequential sub-units (`02a_...`, `02b_...`) before marking `ready_for_dev`.
- **CODER:**
  - Place reusable typed classes and pure functions in `lib/<module>.py`; keep `units/<unit_id>.py` thin and focused on I/O + CLI orchestration.
  - Because unit filenames begin with digits (`01a_...py`), **always** load units in `tests/test_<unit_id>.py` using `importlib.util.spec_from_file_location`—never `from units.<unit_id> import ...` (standard `from lib.<module> import ...` imports work directly).
  - During `failed_test` or `qa_rejected` retries, respect existing `<aikiss>` signatures and return minimal `patch:...` blocks whenever possible.
- **QA:**
  - Begin your response with `VERDICT: verified` or `VERDICT: qa_rejected`.
  - When rejecting (`VERDICT: qa_rejected`), immediately include a machine-readable line pinpointing the exact failing symbol(s):
    `FAULT_SYMBOLS: ["lib/<module>.py::ClassName.method_name"]` or `FAULT_SYMBOLS: ["units/<unit_id>.py::function_name"]`
    followed by a concise, line-specific critique.
- **RESEARCHER:** Active only when `Mode: RESEARCH` is set in `brief/goal.md`; logs `keep`/`discard` outcomes in `RESEARCH_LOG.md` and resets target upstream units to `ready_for_dev`.