<div align="center">

<img src="./aikiss_head_512_mid_2_02_yaw_n22.png" alt="AIKISS logo" width="160" />

`&lt;aikiss&gt;`

# AIKISS: WORKSPACE

**A local multi-agent coding and engineering harness built on the AIKISS Software Design Pattern.**  
Author: **Milan Kazarka** ([LinkedIn](https://www.linkedin.com/in/milankazarka/) | `milan.kazarka.office@gmail.com`)  
Specification & Thesis: **[https://aikiss.dev](https://aikiss.dev)** — *Artificial Intelligence Keep It Small and Simple*

</div>

---

## Overview

**AIKISS: WORKSPACE** is a local software and data-engineering **harness** that coordinates specialized AI agents like a disciplined **Agile / Scrum team** over a transparent, Unix-style workspace.

Instead of handing an entire repository to a single monolithic LLM and hoping it does not produce sprawling, unmaintainable code, this harness enforces strict modularity, small file budgets, automated `pytest` verification, and independent QA sign-off. It supports **local Small Language Models (SLMs) and local LLMs** (via Ollama, `llama.cpp`, or vLLM), **frontier Cloud LLMs** (Gemini, OpenAI, Anthropic, OpenRouter, or any custom OpenAI-compatible gateway), and **hybrid routing** that combines both in the same pipeline.

Learn more about the underlying architecture pattern and thesis at **[https://aikiss.dev](https://aikiss.dev)**.

---

## Local SLMs/LLMs + Cloud LLMs (Flexible & Hybrid Routing)

AIKISS: WORKSPACE is strictly **model- and endpoint-agnostic**: zero model IDs, version strings, fallback chains, or endpoint URLs are hardcoded in Python source files. Everything is declared in `config.yaml` (validated by `config_loader.py`) and switchable on the fly via the `model` command:

* **100% Local / Offline Mode:** Run completely on your own hardware using **Ollama**, **`llama.cpp`**, or **vLLM** (`OLLAMA_HOST` / `OPENAI_BASE_URL`, or custom `base_url` entries in `config.yaml`). Small local coding models (e.g., 7B–14B Qwen/Coder SLMs) execute bounded units cleanly without external API calls or data leaving your machine.
* **Cloud Frontier & Custom Gateway Mode:** Route roles to **Gemini**, **OpenAI**, **Anthropic Claude**, **OpenRouter**, or any custom OpenAI-compatible provider declared under `providers:` (`dialect: openai_compat`) in `config.yaml` without modifying any `.py` file.
* **Hybrid Mode (Recommended):** Pair a fast, low-cost **local SLM** for bounded implementation tasks (`Coder`, `PO`, `Librarian`) with a **cloud reasoning LLM** for high-level system design, architectural escalation, and strict code audits (`Anna`, `QA`, `Researcher`) via `hybrid_defaults:` in `config.yaml`.
* **Automatic Escalation & Local Fallback:** If a smaller local model hits repeated test or QA failures on a difficult unit (`auto_escalate_attempt` in `config.yaml`), the harness automatically escalates that step to `escalation_target`. If a primary endpoint becomes unreachable, `local_fallback` provides seamless offline recovery.

---

## How the Agents Work as an Agile / Scrum Team

Rather than unstructured multi-agent chat, the agents operate as a structured **Agile / Scrum engineering team** collaborating on a shared Markdown backlog (`ARCH.md`) with a strict **Definition of Done**:

| Scrum / Team Role | Harness Agent | Responsibility in the Sprint Loop |
| :--- | :--- | :--- |
| **Knowledge & Reuse Lead** | **Librarian** | Scans `vault/TREE.md` before planning (`VAULT_SHORTLIST.md`) so the team reuses proven modules instead of rebuilding them, and categorizes newly verified bundles after delivery. |
| **System Architect & Release Lead** | **Anna** | Breaks the user's goal (`brief/goal.md`) into an initial pipeline DAG in `ARCH.md`, resolves cross-unit contract escalations, and compiles the final release increment (`handoff/HANDOFF.md`). |
| **Product Owner (PO)** | **PO** | Refines `planned` backlog items into atomic, single-responsibility user stories (`ready_for_dev`) with explicit inputs, outputs, and acceptance criteria. |
| **Software Engineer** | **Coder** | Implements each vertical slice (`units/<id>.py` + shared `lib/<module>.py`) and its paired `pytest` suite (`tests/test_<id>.py`), applying surgical AST symbol patches when fixing defects. |
| **CI / Automated Build Gate** | **Runner** | Deterministically enforces AST line budgets, runs `pytest -v`, and executes the unit CLI against real inputs to verify exit codes and single-line JSON `stdout` telemetry. |
| **QA & Sprint Reviewer** | **QA** | Independently audits the code, tests, and telemetry against `PLAYBOOK.md` and `PRIMER.md` (checking edge cases and look-ahead safety) before marking a unit `verified`. |
| **Continuous Improvement Lead** | **Researcher** | *(Active when `Mode: RESEARCH` is set in `goal.md`)* Evaluates pipeline metrics against `RESEARCH_LOG.md` and drives iterative `keep` / `discard` hypothesis sprints. |

---

## How This Fits AIKISS & Unix KISS — And Why It Helps

AIKISS: WORKSPACE merges the classic **Unix KISS** philosophy (*Keep It Simple, Stupid*) with **AIKISS** (*Artificial Intelligence Keep It Small and Simple*):

1. **Do One Thing Well (Small, Single-Responsibility Units):**  
   Just like Unix utilities, every pipeline stage in `units/` is a focused CLI script (`--input`, `--output`) backed by reusable typed modules in `lib/`. AST guardrails enforce strict size limits (`<= 300` lines per file and `<= 250` lines per class by default) and explicit `<aikiss>` JSON interface headers.
2. **Plain-Text & JSON Interfaces Instead of Opaque State:**  
   Agents coordinate through human-readable Markdown files (`brief/goal.md`, `ARCH.md`, `HANDOFF.md`) and emit `stderr` progress logs plus deterministic single-line JSON `stdout` telemetry—making every handoff inspectable, diffable, and scriptable.
3. **Surgical Fault Localization (`patch:<file>::<symbol>`):**  
   When a test or QA check fails, the harness extracts only the failing AST function or method slice rather than feeding entire files back into the prompt.

### Why This Way of Working Helps
* **Makes Local SLMs Practical and Reliable:** Small 7B–8B local models degrade rapidly when flooded with multi-thousand-line files or sprawling repo context. By scoping every task to a small, well-specified Agile unit with compact `<aikiss>` interface manifests, local SLMs achieve high accuracy with low token usage and fast turnaround.
* **Prevents "Black-Box Spaghetti":** Every unit must pass an AST budget check, an isolated `pytest` suite, real-data CLI execution, and an independent QA audit before moving forward.
* **Keeps Humans in Control:** Because every file is small, modular, and self-documented, a human engineer can read, debug, modify, or take over any part of the codebase in minutes.
* **Compounding Reuse Across Projects:** Verified units, shared `lib/` modules, and classes are automatically archived into `vault/` and indexed by AST signature, allowing future projects to reuse battle-tested building blocks out of the box.

---

## Setup & Installation

### 1. Create a Virtual Environment & Install Dependencies
```bash
git clone <your-repo-url> aikiss-workspace
cd aikiss-workspace

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt