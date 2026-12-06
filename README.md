# alphabox by Milan Kazarka

**Turn plain-English goals and raw data into tested, reusable Python pipelines.**  
Author: **Milan Kazarka** ([LinkedIn](https://www.linkedin.com/in/milankazarka/) | `milan.kazarka.office@gmail.com`)  
Architecture: [AIKISS](https://aikiss.dev) — *Artificial Intelligence Keep It Small and Simple*

---

## What is `alphabox`?
`alphabox` is a local AI engineering workspace that works like a small software team on your machine. Give it a goal in plain English—along with optional datasets in `brief/`—and it breaks the problem into small, single-purpose Python scripts, writes `pytest` suites for every step, executes them on your data, and audits the outputs before handing them over.

Instead of starting from scratch on every project, `alphabox` automatically packages verified scripts and classes into a searchable local **Vault** (`vault/`), allowing future runs to reuse and build on code that already works.

### What You Can Build With It
- **Data & Research Pipelines:** Ingest SQLite, CSV, or Parquet datasets, engineer features, run simulations or parameter sweeps, and render diagnostic charts.
- **Automated Experimentation (`RESEARCH` Mode):** Iterate through hypotheses automatically—keeping changes that improve your target metric in `RESEARCH_LOG.md` and discarding those that do not.
- **Data Cleaning & Reconciliation:** Compare ledgers, detect anomalies or timestamp drift, and generate auditable JSONL/Parquet reports.
- **Reusable Python Toolkits:** Accumulate a tested library of modular scripts and classes across projects using local models (Ollama, vLLM, `llama.cpp`) or cloud APIs (Gemini, OpenAI, Anthropic).

---

## Quick Start

```bash
# 1. Create virtual environment & install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Launch the interactive CLI
python3 cli.py
```

Once inside the CLI, start a run with a plain-English goal:
```text
alphabox> request Ingest brief/events.db (read-only), aggregate hourly metrics, run an out-of-sample parameter sweep, export JSONL summaries, and plot a diagnostic chart.
```

### Interactive CLI Commands
| Command | Description |
| :--- | :--- |
| `request [text]` | Draft `brief/goal.md` from a plain-text goal, preview, and launch a fresh run |
| `continue [text]` | Evolve an existing `goal.md`, `ARCH.md`, and handoff with new requirements |
| `resume` | Resume `loop.py` from current `ARCH.md` state without wiping artifacts |
| `run` | Soft-clean artifacts (`data/`, `handoff/`, `logs/`) and execute `ARCH.md` |
| `hardclean` | Wipe `ARCH.md` and artifacts while preserving `brief/` and `vault/` |
| `vault tree` | View the Librarian-curated domain capability tree (`vault/TREE.md`) |
| `vault search <q>` | Search indexed bundles, units, classes, and functions (`vault/INDEX.jsonl`) |
| `vault inspect <target>` | Inspect a bundle or unit `SPEC.md` (append `--code` to view source) |
| `vault archive` | Manually archive currently verified `units/` and `tests/` into `vault/` |
| `vault rebuild` | Rebuild `vault/INDEX.jsonl` and `vault/TREE.md` from `vault/bundles/` |
| `model` / `key` | Configure LLM providers/models per role and manage `.env` API keys |
| `status` | Display active models, vault stats, and workspace artifact counts |

---

## How It Works
`alphabox` follows the **[AIKISS](https://aikiss.dev)** principle (*Artificial Intelligence Keep It Small and Simple*): complex workflows are decomposed into isolated, self-describing scripts (`units/<id>.py`) that communicate via files on disk and emit deterministic JSON telemetry to `stdout`.

Specialized agents coordinate through a shared Markdown state file (`ARCH.md`) rather than open-ended chat loops:

| Role | Responsibility |
| :--- | :--- |
| **Librarian** | Searches `vault/TREE.md` before planning to surface reusable units/classes (`VAULT_SHORTLIST.md`), and organizes newly archived bundles into domain categories after delivery. |
| **Anna** | Designs the initial pipeline DAG and schemas in `ARCH.md`, and compiles final verified deliverables into `handoff/HANDOFF.md`. |
| **PO** | Breaks planned architectural stages into atomic, single-responsibility unit specs with explicit inputs, outputs, and acceptance criteria. |
| **Coder** | Writes each isolated unit (`units/<id>.py`) and its paired `pytest` suite (`tests/test_<id>.py`), automatically fixing failures if tests or QA reject a unit. |
| **Runner** | Deterministically executes `pytest` and runs each unit CLI on real data, verifying exit codes and JSON `stdout` telemetry. |
| **QA** | Independently audits unit code, tests, and output statistics against `PLAYBOOK.md` and `PRIMER.md` (checking edge cases and look-ahead safety) before marking a unit `verified`. |
| **Researcher** | *(Active when `Mode: RESEARCH` is set in `goal.md`)* Evaluates pipeline metrics against `RESEARCH_LOG.md` and proposes targeted upstream improvements across iterations. |

---

## Workspace Layout
```text
alphabox/
├── cli.py              # Interactive control plane & vault browser
├── loop.py             # Sequential execution engine & test runner
├── api.py              # Multi-provider LLM client with retry/backoff
├── vault_tool.py       # AST code indexer & bundle archiver
├── clean.py            # Soft and hard workspace cleanup utility
├── config.yaml         # Per-role model routing, retries & vault settings
├── requirements.txt    # Python runtime & data pipeline dependencies
├── PRIMER.md           # Core AIKISS runtime rules & file protocol
├── PLAYBOOK.md         # Engineering, testing & vault reuse standards
├── create_release.sh   # Clean release packager (excludes secrets/datasets)
├── brief/              # Input goal.md and read-only source datasets
├── units/              # Self-contained executable pipeline units
├── tests/              # Isolated pytest suites per unit
├── data/               # Intermediate Parquet/JSON artifacts
├── handoff/            # Final deliverables & HANDOFF.md
└── vault/              # Verified reusable bundles, INDEX.jsonl & TREE.md
```

---

## Packaging a Clean Release
Run `./create_release.sh` to generate a clean, secret-free archive under `releases/`—automatically stripping `.env`, `.venv/`, runtime logs, datasets, and active run artifacts (`ARCH.md`, `units/`, `tests/`, `vault/`) while preserving the core runtime and documentation.