# PLAYBOOK.md — Engineering Standards & Multi-Agent Protocol

## 1. Execution Modes
- **BUILD Mode (Default):** Decompose `brief/goal.md` into atomic AIKISS units in `ARCH.md`, implement, verify via AST size gates + `pytest` + CLI execution + QA review, stage deliverables in `handoff/`, and archive verified code into `vault/`.
- **RESEARCH Mode (`Mode: RESEARCH` in `brief/goal.md`):** After initial unit verification, iteratively evaluate metrics against `RESEARCH_LOG.md`, propose falsifiable hypotheses, update target units, and keep or discard changes based on empirical validation.
- **Empirical Escalation Rule:** Whenever a quantitative `BUILD` pipeline completes with flat out-of-sample (OOS) uplift across ranked features or regimes, transition to `RESEARCH` mode to diagnose feature scaling, threshold bucketing, and conditioning rules before final handoff.

---

## 2. Unit Design & AIKISS Contract (`units/<unit_id>.py`)
1. **Single Responsibility & Line Budgets:**
   - Each unit performs one well-defined transformation (ingestion, resampling, feature extraction, modeling/signal generation, evaluation, export, or visualization).
   - **Hard Size Limits:** Maximum **300 lines per file** and **250 lines per class**. Oversized modules trigger an immediate deterministic `status: needs_split` before tests run.
2. **Self-Describing `<aikiss>` Manifest Header:**
   - Every Python unit and test file begins with a module docstring containing `<aikiss>{...}</aikiss>` JSON metadata (`unit_id`, `purpose`, `temporal_mode`, `inputs`, `outputs`). The runtime automatically populates and refreshes the `"symbols"` AST map (`classes`, `methods`, `functions`, `lines`, `calls`).
3. **CLI Interface:** Support `--input` and `--output` arguments (with sensible defaults matching `ARCH.md`), exit `0` on success, and exit non-zero with a clear message on contract violations.
4. **Telemetry & Progress:**
   - Stream human-readable step progress (`[1/N] ...`) to `stderr`.
   - Emit exactly one single-line valid JSON telemetry object to `stdout` upon completion (`unit_id`, `rows_in`, `rows_out`, `null_counts`, and domain `summary` metrics).
5. **Determinism & Safety:**
   - Never mutate raw inputs inside `brief/` (open SQLite databases with `mode=ro`).
   - Handle empty DataFrames, zero-variance/zero-volume rows, and `NaN`/`Inf` values gracefully without crashing.
6. **Scale-Invariant Multi-Horizon Scoring:**
   - Continuous regime scores, z-scores, and normalized indicators computed across multiple horizons (`1h` through `1M`) MUST remain scale-invariant with respect to window length $N$ (never divide a price-level dispersion metric by $\sqrt{N}$).
   - Multi-timeframe connectors and feature extractors MUST expose scores and discrete states for **all** evaluated timeframes alongside the selected `best_timeframe`.
7. **Canonical Timestamp, Label & Stream-Flush Contracts:**
   - Resampled bar timestamps (`bar_close_ts`), discrete signal names (e.g., `golden_cross` / `death_cross`), and policy schema keys MUST match `ARCH.md` identically across batch units and standalone `handoff/` modules.
   - Streaming connectors MUST NOT emit incomplete trailing buckets as closed bars on `flush()` unless explicitly configured for partial-bar emission.

---

## 3. Temporal Integrity, Testing & Surgical Patching
- **Dynamic Imports (`tests/test_<unit_id>.py`):** Unit filenames begin with digits (e.g., `01a_ingest_m1.py`). Tests MUST load units via `importlib.util.spec_from_file_location` rather than static `from units.01a_... import ...` statements.
- **Mandatory Coverage:**
  1. **Schema & Dtype Verification:** Verify exact column names, dtypes, and zero unexpected nulls on happy-path outputs.
  2. **Edge-Case & Empty Handling:** Verify graceful behavior on empty inputs, zero-variance/zero-volume bars, and insufficient warmup lengths.
  3. **Shifted-Future Invariance (`temporal_mode: causal`):** Perturbing observations strictly after evaluation timestamp $t_{\text{eval}}$ must produce bit-identical outputs for all rows $\le t_{\text{eval}}$.
  4. **Statistical Non-Degeneracy & Distribution Sanity:**
     - Classification and regime-bucketing units MUST verify on non-trivial data that at least 3 distinct regime states are populated and no single bucket contains $> 80\%$ of observations.
     - Multi-timeframe or parameter-grid ranking units MUST assert non-identical metrics across candidates (`nunique > 1` on OOS expectancy, correlation, or rank score).
     - Bidirectional signal units MUST assert both long (`+1`) and short (`-1`) signals occur on oscillating test series.
  5. **Cross-Stage Upstream Parity (`handoff/*.py`):** Standalone connectors and exported modules MUST assert numerical (`np.isclose`) and exact timestamp/label parity directly against upstream pipeline Parquet/JSON artifacts on overlapping windows, in addition to internal streaming-vs-batch parity.
- **Visual & Artifact QA Gate (`*.png`):**
  - Visualization units must assert non-empty raster dimensions, non-flat plotted series, and distinct visual encodings (colors/markers) for opposing signal directions.
  - `QA` must inspect rendered `.png` artifacts directly alongside source code before marking a visualization unit `verified`.
- **Surgical Patching (`failed_test` / `qa_rejected`):**
  - `QA` rejections MUST emit the narrowest failing leaf symbol (`FAULT_SYMBOLS: ["units/<unit_id>.py::ClassName.method"]`), omitting bare parent `ClassName` entries whenever specific methods are identified so `ast_context` isolates the exact method slice.
  - `Coder` receives localized `<aikiss>` slices (manifest, imports, failing symbol body, 1-hop callee signatures) and emits minimal `patch:<rel_path>::<symbol>` blocks whenever structural rewrites are unnecessary.
- **Cross-Unit Escalation:** When a unit reaches `auto_escalate_attempt`, `Anna` inspects `ARCH.md` and unit `<aikiss>` manifests (without raw source files) to resolve cross-unit schema or boundary mismatches before `Coder` retries on the escalated model.

---

## 4. Code Vault & Librarian Protocol
- **Pre-Build Discovery (`VAULT_SHORTLIST.md`):** Before `ANNA` designs `ARCH.md`, the `Librarian` inspects `vault/TREE.md` and candidate `SPEC.md` files to identify verified units, classes, or functions for reuse.
- **Reuse Contracts in `ARCH.md`:** When reusing vault code, declare:
  - `- vault_ref: <bundle>/<unit_id>[#<SymbolName>]`
  - `- reuse_mode: exact_copy | adapt_schema | borrow_class`
  - `- adaptation_notes: <explicit schema or parameter adjustments>`
- **Post-Handoff Archival:** On `PROJECT_COMPLETE`, verified `units/`, `lib/`, and `tests/` are packaged into immutable bundles under `vault/bundles/<timestamp>_<slug>/` with `<aikiss>` AST-generated `SPEC.md`, line counts, call graphs, and `vault/INDEX.jsonl` entries, and `Librarian` organizes `vault/TREE.md` by domain.