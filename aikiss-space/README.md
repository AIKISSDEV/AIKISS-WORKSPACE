---
title: AIKISS: WORKSPACE
emoji: 📦
colorFrom: gray
colorTo: blue
sdk: gradio
sdk_version: 5.29.0
python_version: "3.11"
app_file: app.py
suggested_hardware: zero-a10g
fullWidth: true
short_description: Turn plain-English goals and data into Python pipelines
tags:
  - code-generation
  - data-pipelines
  - python
  - multi-agent
  - aikiss
pinned: false
---

# AIKISS: WORKSPACE by Milan Kazarka

**Turn plain-English goals and raw data into tested, reusable Python pipelines.**  
Author: **Milan Kazarka** ([LinkedIn](https://www.linkedin.com/in/milankazarka/) | `milan.kazarka.office@gmail.com`)  
Architecture: [AIKISS](https://aikiss.dev) — *Artificial Intelligence Keep It Small and Simple*

`AIKISS: WORKSPACE` decomposes plain-English goals and datasets into isolated, single-purpose Python scripts (`units/`, `lib/`), generates paired `pytest` suites (`tests/`), verifies outputs against `PLAYBOOK.md` and `PRIMER.md`, and archives working modules into a searchable `vault/` for reuse across runs.

### Quick Start
1. **Connect an LLM Provider (`Terminal` tab):** Select a provider (`1`–`7` for Gemini, OpenAI, Anthropic, OpenRouter, Ollama, Hybrid, or vLLM / `llama.cpp`) and enter your API key directly in the interactive CLI prompt. Credentials stay inside your session's ephemeral `.env` and are excluded from `.zip` exports.
2. **Add Data or Customize Rules (Optional):** Upload `CSV`, `Parquet`, `SQLite`, or `Markdown` files into `brief/` under **Brief & Data**, or adjust engineering and runtime standards under **Playbook & Primer**.
3. **Build & Iterate (`Terminal` tab):** Run `request <your goal>` to draft `brief/goal.md` and execute the pipeline, `continue <changes>` to evolve an existing build, or `status`, `model`, `key`, `lint`, and `vault` to manage your workspace.
4. **Inspect & Export (`Workspace Files` / `Download Workspace (.zip)`):** Preview generated `handoff/`, `units/`, `lib/`, `tests/`, and `vault/` artifacts in the browser or download the complete workspace archive.