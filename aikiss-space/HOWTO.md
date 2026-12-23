# How to Use `AIKISS: WORKSPACE`

`AIKISS: WORKSPACE` turns plain-English goals and datasets into tested, modular Python pipelines (`units/`, `lib/`, `tests/`), packages final reports in `handoff/`, and archives verified code into `vault/` for reuse.

---

### 1. Connect an LLM Provider
On startup, the terminal asks which provider you want to use (`1`–`7`):
* **Cloud APIs (`1` Gemini, `2` OpenAI, `3` Anthropic, `4` OpenRouter):** Select the number, then paste your API key when prompted (saved only to your ephemeral session `.env` and excluded from `.zip` downloads).
* **Local / Custom (`5` Ollama, `6` Hybrid, `7` vLLM / `llama.cpp`):** Enter your local model name or `OPENAI_BASE_URL`.
* **Switch later:** Type `model` to change providers/models or `key` to update credentials at any time.

---

### 2. Add Data (Optional)
Open the **Brief & Data** tab to upload `CSV`, `Parquet`, `SQLite` (`.db`), or `Markdown` files into `brief/`. You can also write or edit `brief/goal.md` directly there.

---

### 3. Build, Extend, or Experiment
Run commands in the `AIKISS: WORKSPACE>` prompt above:

| Command | What it does |
| :--- | :--- |
| `request <your goal>` | Drafts `brief/goal.md` from plain English, previews it, and runs the full build + `pytest` + QA pipeline (`y` to run, `s` to save only). |
| `continue <changes>` | Evolves an existing `goal.md`, `ARCH.md`, and `handoff/` with new features while preserving already-verified units. |
| `run` | Soft-cleans `data/`, `handoff/`, and `logs/` and re-executes `ARCH.md`. |
| `resume` | Resumes `loop.py` from the current `ARCH.md` state without wiping existing artifacts. |
| `hardclean` | Wipes `ARCH.md` and generated artifacts while keeping `brief/` and `vault/`. |
| `vault tree` / `vault search <q>` | Browse or search verified reusable modules archived from completed runs. |
| `lint` | Verify AST line budgets (`<=300L`/file, `<=250L`/class) and `<aikiss>` headers. |
| `status` | Inspect active models, vault counts, and generated file counts. |

**Example:**
```text
request Read brief/DAT_MT_EURUSD_M1_202610.csv, compute causal rolling volatility and session features without look-ahead bias, run an out-of-sample walk-forward evaluation, and save summary metrics and plots to handoff/.
```

*Tip: Add `Mode: RESEARCH` inside `brief/goal.md` to enable iterative hypothesis testing tracked in `RESEARCH_LOG.md`, or customize agent rules anytime in the **Playbook & Primer** tab.*

---

### 4. Inspect & Export Results
* Open **Workspace Files** to inspect `handoff/HANDOFF.md`, `ARCH.md`, generated scripts in `units/` and `lib/`, `pytest` suites in `tests/`, and archived modules in `vault/`.
* Click **Download Workspace (.zip)** at the top to export all code, data, and reports (secrets in `.env` are automatically stripped).