from __future__ import annotations

import asyncio
import fcntl
import os
import platform
import pty
import re
import select
import shutil
import signal
import sqlite3
import struct
import sys
import tempfile
import termios
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import gradio as gr

try:
    import spaces
except ImportError:

    class _FallbackSpaces:
        @staticmethod
        def GPU(fn=None, **_kwargs):
            return fn if fn is not None else (lambda f: f)

    spaces = _FallbackSpaces()  # type: ignore[assignment]

REPO_ROOT = Path(__file__).resolve().parent
RUNTIME_FILES = (
    "api.py",
    "ast_context.py",
    "clean.py",
    "cli.py",
    "llm.py",
    "loop.py",
    "run.py",
    "vault_tool.py",
    "config.yaml",
    "HOWTO.md",
    "PLAYBOOK.md",
    "PRIMER.md",
)
EXPORT_ROOTS = (
    "ARCH.md",
    "handoff",
    "units",
    "lib",
    "tests",
    "vault",
    "data",
    "brief",
    "logs",
    "HOWTO.md",
    "PLAYBOOK.md",
    "PRIMER.md",
    "RESEARCH_LOG.md",
)
SUMMARY_DIRS = ("handoff", "units", "lib", "tests", "vault", "data", "brief")

_DEFAULT_HOWTO_FALLBACK = (
    "### Quick Start\n"
    "1. Select an LLM provider (`1`–`7`) and paste your API key in the terminal above.\n"
    "2. Optionally upload datasets (`CSV`, `Parquet`, `SQLite`) in **Brief & Data**.\n"
    "3. Run `request <your plain-English goal>` to generate, test, and verify your pipeline.\n"
    "4. Inspect `handoff/HANDOFF.md`, `units/`, and `vault/` in **Workspace Files** or click **Download Workspace (.zip)**."
)

_ANSI_RE = re.compile(r"\x1b(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
_PROMPT_TAIL_RE = re.compile(r"(?:alphabox>|]:|>|:)\s*$")
_MAX_BUFFER_CHARS = 160_000

_SUBPROCESS_GUARD_CODE = """
import runpy, socket, sys
_orig_bind = socket.socket.bind
def _guarded_bind(self, addr):
    if isinstance(addr, tuple) and len(addr) >= 2 and int(addr[1]) in (7860, 7861):
        raise OSError(98, f"Blocked child server bind on {addr} in headless sandbox")
    return _orig_bind(self, addr)
socket.socket.bind = _guarded_bind
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""

TERMINAL_STYLE_HTML = """
<style>
#alphabox-terminal {
    margin-bottom: 0 !important;
    padding: 0 !important;
    border: 1px solid #2b3445 !important;
    border-bottom: none !important;
    border-radius: 8px 8px 0 0 !important;
    background: #0b0f17 !important;
    overflow: hidden !important;
}
#alphabox-terminal .cm-editor {
    height: 440px !important;
    max-height: 440px !important;
    min-height: 440px !important;
    background: #0b0f17 !important;
    color: #e6edf3 !important;
    border: none !important;
    outline: none !important;
}
#alphabox-terminal .cm-scroller {
    height: 440px !important;
    max-height: 440px !important;
    overflow-y: auto !important;
    overflow-x: auto !important;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace !important;
    font-size: 13px !important;
    line-height: 1.45 !important;
}
#alphabox-terminal .cm-gutters {
    background: #0b0f17 !important;
    color: #64748b !important;
    border-right: 1px solid #1e293b !important;
    user-select: none !important;
}
#alphabox-terminal .cm-content {
    padding: 10px 0 !important;
}
#alphabox-terminal .cm-line {
    padding: 0 12px !important;
}
#alphabox-prompt-row {
    margin-top: 0 !important;
    padding: 6px 8px !important;
    background: #111827 !important;
    border: 1px solid #2b3445 !important;
    border-radius: 0 0 8px 8px !important;
    align-items: center !important;
    gap: 8px !important;
}
#alphabox-cmd-input {
    padding: 0 !important;
    border: none !important;
    background: transparent !important;
}
#alphabox-cmd-input textarea,
#alphabox-cmd-input input {
    background: #0b0f17 !important;
    color: #f8fafc !important;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace !important;
    font-size: 13px !important;
    border: 1px solid #334155 !important;
    border-radius: 6px !important;
    padding: 8px 10px !important;
}
#alphabox-howto-box {
    margin-top: 12px !important;
    border: 1px solid #2b3445 !important;
    border-radius: 8px !important;
}
</style>
"""

TERMINAL_AUTOSCROLL_JS = """
() => {
    if (window.__alphaboxTermInit) return;
    window.__alphaboxTermInit = true;
    let lastScrollHeight = -1;
    let userScrolledUp = false;

    const attach = () => {
        const scroller = document.querySelector('#alphabox-terminal .cm-scroller, #alphabox-terminal textarea');
        if (!scroller) return;

        if (!scroller.__abBound) {
            scroller.__abBound = true;
            scroller.addEventListener('scroll', () => {
                const distFromBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight;
                userScrolledUp = distFromBottom > 48;
            });
        }

        const cmdEl = document.querySelector('#alphabox-cmd-input textarea, #alphabox-cmd-input input');
        if (cmdEl && !cmdEl.__abBound) {
            cmdEl.__abBound = true;
            cmdEl.addEventListener('keydown', (e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                    userScrolledUp = false;
                }
            });
        }

        const sendBtn = document.querySelector('#alphabox-send-btn');
        if (sendBtn && !sendBtn.__abBound) {
            sendBtn.__abBound = true;
            sendBtn.addEventListener('click', () => {
                userScrolledUp = false;
            });
        }

        if (scroller.scrollHeight !== lastScrollHeight) {
            lastScrollHeight = scroller.scrollHeight;
            if (!userScrolledUp) {
                scroller.scrollTop = scroller.scrollHeight;
            }
        }
    };

    setInterval(attach, 100);
}
"""


@dataclass
class _PtySession:
    run_dir: Path
    master_fd: int
    proc: object
    buffer: str = ""
    busy: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def is_alive(self) -> bool:
        return self.proc.poll() is None  # type: ignore[attr-defined]

    def append_raw(self, raw_bytes: bytes) -> str:
        text = raw_bytes.decode("utf-8", errors="replace")
        text = _ANSI_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
        if not text:
            return ""
        self.buffer = (self.buffer + text)[-_MAX_BUFFER_CHARS:]
        return text

    def at_prompt(self) -> bool:
        tail = self.buffer[-120:] if self.buffer else ""
        return bool(_PROMPT_TAIL_RE.search(tail))

    def drain_available(self, wait_s: float = 0.05) -> str:
        chunks: list[str] = []
        deadline = time.monotonic() + wait_s
        while True:
            remaining = max(0.0, deadline - time.monotonic())
            try:
                rlist, _, _ = select.select([self.master_fd], [], [], remaining)
            except (OSError, ValueError):
                break
            if not rlist:
                break
            try:
                data = os.read(self.master_fd, 4096)
            except BlockingIOError:
                break
            except OSError:
                break
            if not data:
                break
            chunks.append(self.append_raw(data))
            deadline = time.monotonic() + 0.02
        return "".join(chunks)

    def write_input(self, text: str) -> None:
        if not self.is_alive():
            return
        os.write(self.master_fd, text.encode("utf-8"))

    def send_interrupt(self) -> None:
        if not self.is_alive():
            return
        try:
            os.write(self.master_fd, b"\x03")
        except OSError:
            pass

    def close(self) -> None:
        try:
            if self.is_alive():
                os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)  # type: ignore[attr-defined]
        except Exception:
            try:
                self.proc.terminate()  # type: ignore[attr-defined]
            except Exception:
                pass
        try:
            os.close(self.master_fd)
        except OSError:
            pass


SESSIONS: dict[str, Path] = {}
PTY_SESSIONS: dict[str, _PtySession] = {}


def _get_or_create_sandbox(session_id: str | None) -> tuple[str, Path]:
    sid = (session_id or "").strip()
    if sid and sid in SESSIONS and SESSIONS[sid].exists():
        return sid, SESSIONS[sid]

    new_id = sid or uuid.uuid4().hex[:12]
    run_dir = Path(tempfile.gettempdir()) / f"alphabox_web_{new_id}"
    if run_dir.exists():
        shutil.rmtree(run_dir, ignore_errors=True)

    for sub in ("brief", "data", "units", "tests", "lib", "handoff", "logs", "vault"):
        (run_dir / sub).mkdir(parents=True, exist_ok=True)

    for fname in RUNTIME_FILES:
        src = REPO_ROOT / fname
        if src.is_file():
            shutil.copy2(src, run_dir / fname)

    for pkg_name in ("alphabox", "vault"):
        pkg_src = REPO_ROOT / pkg_name
        if pkg_src.is_dir():
            shutil.copytree(
                pkg_src,
                run_dir / pkg_name,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )

    venv_link = run_dir / ".venv"
    if not venv_link.exists():
        venv_link.symlink_to(Path(sys.prefix).resolve())

    SESSIONS[new_id] = run_dir
    return new_id, run_dir


def _read_sandbox_doc(run_dir: Path, filename: str) -> str:
    target = run_dir / filename
    return target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""


def _load_howto_text(run_dir: Path | None = None) -> str:
    candidates = []
    if run_dir is not None:
        candidates.append(run_dir / "HOWTO.md")
    candidates.extend([REPO_ROOT / "HOWTO.md", REPO_ROOT.parent / "HOWTO.md"])
    for path in candidates:
        if path.is_file():
            content = path.read_text(encoding="utf-8", errors="replace").strip()
            if content:
                return content
    return _DEFAULT_HOWTO_FALLBACK


def _list_workspace_files(run_dir: Path) -> list[str]:
    items: list[str] = []
    for root_name in EXPORT_ROOTS:
        target = run_dir / root_name
        if target.is_file():
            items.append(root_name)
        elif target.is_dir():
            for child in sorted(target.rglob("*")):
                if (
                    child.is_file()
                    and "__pycache__" not in child.parts
                    and child.name not in {".env", "__init__.py"}
                ):
                    items.append(str(child.relative_to(run_dir)))
    return items


def _format_workspace_summary(run_dir: Path) -> str:
    parts: list[str] = []
    for d in SUMMARY_DIRS:
        p = run_dir / d
        if p.is_dir():
            cnt = sum(
                1
                for f in p.rglob("*")
                if f.is_file() and "__pycache__" not in f.parts and f.name not in {".env", "__init__.py"}
            )
            parts.append(f"`{d}/`: {cnt}")
    return "Workspace artifacts — " + " | ".join(parts)


def _pick_default_file(files: list[str], current: str | None = None) -> str | None:
    if current and current in files and not current.startswith(("HOWTO", "PLAYBOOK", "PRIMER", "RESEARCH_LOG")):
        return current
    for preferred in ("handoff/HANDOFF.md", "ARCH.md", "vault/TREE.md", "brief/goal.md"):
        if preferred in files:
            return preferred
    for prefix in ("handoff/", "units/", "lib/", "tests/", "vault/", "data/"):
        for f in files:
            if f.startswith(prefix):
                return f
    return files[0] if files else None


def _build_session_env(run_dir: Path) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(run_dir),
        "TMPDIR": str(run_dir),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TERM": "xterm-256color",
        "PYTHONUNBUFFERED": "1",
        "PIP_KEYRING_PROVIDER": "disabled",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "ALPHABOX_HEADLESS": "1",
    }
    env_file = run_dir / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            key = k.strip()
            if key in {"PORT", "GRADIO_SERVER_PORT", "SERVER_PORT", "GRADIO_SERVER_NAME"}:
                continue
            env[key] = v.strip().strip('"').strip("'")
    return env


def _spawn_cli_pty(sid: str, run_dir: Path, force_restart: bool = False) -> _PtySession:
    import subprocess

    existing = PTY_SESSIONS.get(sid)
    if existing is not None:
        if not force_restart and existing.is_alive():
            return existing
        existing.close()
        PTY_SESSIONS.pop(sid, None)

    master_fd, slave_fd = pty.openpty()
    try:
        winsize = struct.pack("HHHH", 32, 120, 0, 0)
        fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, winsize)
    except Exception:
        pass

    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", _SUBPROCESS_GUARD_CODE, "cli.py"],
        cwd=str(run_dir),
        env=_build_session_env(run_dir),
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        close_fds=True,
        start_new_session=True,
    )
    os.close(slave_fd)
    os.set_blocking(master_fd, False)

    session = _PtySession(run_dir=run_dir, master_fd=master_fd, proc=proc)
    PTY_SESSIONS[sid] = session

    deadline = time.monotonic() + 12.0
    while time.monotonic() < deadline:
        session.drain_available(wait_s=0.15)
        if session.at_prompt() or not session.is_alive():
            session.drain_available(wait_s=0.08)
            break

    return session


def _export_zip(session_id: str | None) -> str | None:
    sid, run_dir = _get_or_create_sandbox(session_id)
    zip_path = Path(tempfile.gettempdir()) / f"alphabox_bundle_{sid}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_path in _list_workspace_files(run_dir):
            full_path = run_dir / rel_path
            if full_path.is_file() and full_path.name != ".env":
                zf.write(full_path, arcname=rel_path)
    return str(zip_path)


@spaces.GPU(duration=15)
def check_runtime_env() -> str:
    return f"ZeroGPU runtime active | Python {platform.python_version()}"


def on_inspect_file(sid: str | None, rel_path: str | None) -> str:
    _, run_dir = _get_or_create_sandbox(sid)
    if not rel_path:
        return ""
    target = run_dir / rel_path
    if not target.is_file():
        return f"File not found: {rel_path}"
    if target.suffix in {".db", ".sqlite", ".sqlite3"}:
        try:
            with sqlite3.connect(target) as conn:
                tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
                lines = [f"SQLite DB: {rel_path}", f"Tables: {tables}"]
                for tbl in tables:
                    cnt = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                    sample = conn.execute(f"SELECT * FROM {tbl} LIMIT 5").fetchall()
                    lines.append(f"- {tbl}: {cnt} rows | first 5: {sample}")
                return "\n".join(lines)
        except Exception as exc:
            return f"SQLite inspection error: {exc}"
    return target.read_text(encoding="utf-8", errors="replace")[:30_000]


def on_load(session_id: str | None):
    sid, run_dir = _get_or_create_sandbox(session_id)
    pty_sess = _spawn_cli_pty(sid, run_dir, force_restart=False)
    goal_text = _read_sandbox_doc(run_dir, "brief/goal.md")
    playbook_text = _read_sandbox_doc(run_dir, "PLAYBOOK.md")
    primer_text = _read_sandbox_doc(run_dir, "PRIMER.md")
    howto_text = _load_howto_text(run_dir)
    files = _list_workspace_files(run_dir)
    selected = _pick_default_file(files)
    return (
        sid,
        f"Sandbox `{sid}` active (`{run_dir}`)",
        goal_text,
        playbook_text,
        primer_text,
        _format_workspace_summary(run_dir),
        gr.Dropdown(choices=files, value=selected),
        on_inspect_file(sid, selected),
        pty_sess.buffer,
        howto_text,
    )


def on_save_goal(sid, goal_text):
    active_sid, run_dir = _get_or_create_sandbox(sid)
    goal_path = run_dir / "brief" / "goal.md"
    goal_path.parent.mkdir(parents=True, exist_ok=True)
    goal_path.write_text(goal_text or "", encoding="utf-8")
    files = _list_workspace_files(run_dir)
    selected = "brief/goal.md" if "brief/goal.md" in files else _pick_default_file(files)
    return (
        f"Saved `brief/goal.md` ({len((goal_text or '').splitlines())} lines)",
        _format_workspace_summary(run_dir),
        gr.Dropdown(choices=files, value=selected),
        on_inspect_file(active_sid, selected),
    )


def _save_root_markdown(sid: str | None, filename: str, content: str | None, current_file: str | None):
    active_sid, run_dir = _get_or_create_sandbox(sid)
    target = run_dir / filename
    target.write_text(content or "", encoding="utf-8")
    files = _list_workspace_files(run_dir)
    selected = current_file if current_file in files else _pick_default_file(files)
    viewer_val = on_inspect_file(active_sid, selected) if current_file == filename else gr.update()
    return (
        f"Saved `{filename}` ({len((content or '').splitlines())} lines)",
        gr.Dropdown(choices=files, value=selected),
        viewer_val,
    )


def on_save_playbook(sid, playbook_text, current_file):
    return _save_root_markdown(sid, "PLAYBOOK.md", playbook_text, current_file)


def on_save_primer(sid, primer_text, current_file):
    return _save_root_markdown(sid, "PRIMER.md", primer_text, current_file)


def on_upload_brief(sid, uploaded_files):
    active_sid, run_dir = _get_or_create_sandbox(sid)
    if not uploaded_files:
        return "No files selected.", gr.update(), gr.update(), gr.update()
    saved_names: list[str] = []
    for f in uploaded_files:
        src = Path(f.name)
        dest = run_dir / "brief" / src.name
        shutil.copy2(src, dest)
        saved_names.append(src.name)
    files = _list_workspace_files(run_dir)
    selected = f"brief/{saved_names[0]}"
    return (
        f"Uploaded to `brief/`: {', '.join(saved_names)}",
        _format_workspace_summary(run_dir),
        gr.Dropdown(choices=files, value=selected),
        on_inspect_file(active_sid, selected),
    )


async def on_exec_cmd(sid, cmd_input, current_file):
    active_sid, run_dir = _get_or_create_sandbox(sid)
    pty_sess = await asyncio.to_thread(_spawn_cli_pty, active_sid, run_dir, False)

    line = (cmd_input or "").rstrip("\r\n")
    await asyncio.to_thread(pty_sess.write_input, f"{line}\n")
    pty_sess.busy = True
    try:
        await asyncio.to_thread(pty_sess.drain_available, 0.08)
        yield pty_sess.buffer, "", gr.update(), gr.update(), gr.update()

        deadline = time.monotonic() + 300.0
        last_activity = time.monotonic()
        while time.monotonic() < deadline:
            new_text = await asyncio.to_thread(pty_sess.drain_available, 0.25)
            if new_text:
                last_activity = time.monotonic()
                yield pty_sess.buffer, gr.update(), gr.update(), gr.update(), gr.update()

            if not pty_sess.is_alive():
                await asyncio.to_thread(pty_sess.drain_available, 0.1)
                pty_sess.buffer = (
                    pty_sess.buffer + "\n[CLI exited — send any command or click Restart CLI to start again]\n"
                )[-_MAX_BUFFER_CHARS:]
                break

            if pty_sess.at_prompt():
                extra = await asyncio.to_thread(pty_sess.drain_available, 0.12)
                if not extra:
                    break
                last_activity = time.monotonic()
                yield pty_sess.buffer, gr.update(), gr.update(), gr.update(), gr.update()

            if time.monotonic() - last_activity > 120.0:
                break
    finally:
        pty_sess.busy = False

    files = _list_workspace_files(run_dir)
    selected = _pick_default_file(files, current_file)
    yield (
        pty_sess.buffer,
        gr.update(),
        _format_workspace_summary(run_dir),
        gr.Dropdown(choices=files, value=selected),
        on_inspect_file(active_sid, selected),
    )


def on_interrupt_cli(sid, current_file):
    active_sid, run_dir = _get_or_create_sandbox(sid)
    pty_sess = PTY_SESSIONS.get(active_sid)
    if pty_sess and pty_sess.is_alive():
        pty_sess.send_interrupt()
        pty_sess.drain_available(0.25)
        out = pty_sess.buffer
    else:
        out = "No active CLI process running."
    files = _list_workspace_files(run_dir)
    selected = _pick_default_file(files, current_file)
    return out, _format_workspace_summary(run_dir), gr.Dropdown(choices=files, value=selected)


def on_restart_cli(sid, current_file):
    active_sid, run_dir = _get_or_create_sandbox(sid)
    pty_sess = _spawn_cli_pty(active_sid, run_dir, force_restart=True)
    files = _list_workspace_files(run_dir)
    selected = _pick_default_file(files, current_file)
    return (
        f"Restarted CLI in `{run_dir}`",
        pty_sess.buffer,
        _format_workspace_summary(run_dir),
        gr.Dropdown(choices=files, value=selected),
    )


def on_refresh_files(sid, current_file):
    active_sid, run_dir = _get_or_create_sandbox(sid)
    files = _list_workspace_files(run_dir)
    selected = _pick_default_file(files, current_file)
    return (
        _format_workspace_summary(run_dir),
        gr.Dropdown(choices=files, value=selected),
        on_inspect_file(active_sid, selected),
    )


def on_reset_session(sid):
    old_id = (sid or "").strip()
    old_pty = PTY_SESSIONS.pop(old_id, None)
    if old_pty is not None:
        old_pty.close()
    if old_id in SESSIONS:
        shutil.rmtree(SESSIONS.pop(old_id), ignore_errors=True)

    new_id = uuid.uuid4().hex[:12]
    new_sid, run_dir = _get_or_create_sandbox(new_id)
    pty_sess = _spawn_cli_pty(new_sid, run_dir, force_restart=True)
    playbook_text = _read_sandbox_doc(run_dir, "PLAYBOOK.md")
    primer_text = _read_sandbox_doc(run_dir, "PRIMER.md")
    howto_text = _load_howto_text(run_dir)
    files = _list_workspace_files(run_dir)
    selected = _pick_default_file(files)
    return (
        new_sid,
        f"New sandbox `{new_sid}` active (`{run_dir}`)",
        "",
        playbook_text,
        primer_text,
        pty_sess.buffer,
        _format_workspace_summary(run_dir),
        gr.Dropdown(choices=files, value=selected),
        on_inspect_file(new_sid, selected),
        howto_text,
    )


with gr.Blocks(title="alphabox by Milan Kazarka") as demo:
    session_state = gr.State("")
    gr.HTML(TERMINAL_STYLE_HTML)

    gr.Markdown(
        "# alphabox by Milan Kazarka\n"
        "**Turn plain-English goals and raw data into tested, reusable Python pipelines.**  \n"
        "Author: **Milan Kazarka** ([LinkedIn](https://www.linkedin.com/in/milankazarka/) | "
        "`milan.kazarka.office@gmail.com`) · "
        "Architecture: [AIKISS](https://aikiss.dev) — *Artificial Intelligence Keep It Small and Simple*\n\n"
        "Select an LLM provider and enter your API key in the terminal below, run `request <your goal>` to decompose, test, "
        "and verify modular Python scripts in `units/` and `lib/`, and inspect or download the resulting `handoff/` and `vault/` artifacts."
    )

    with gr.Row():
        status_md = gr.Markdown("Starting alphabox CLI...")
        reset_btn = gr.Button("New Sandbox", variant="secondary", size="sm")
        restart_cli_btn = gr.Button("Restart CLI", variant="secondary", size="sm")
        download_btn = gr.DownloadButton("Download Workspace (.zip)", variant="primary", size="sm")
        gpu_btn = gr.Button("Verify ZeroGPU", variant="secondary", size="sm")

    with gr.Tabs():
        with gr.Tab("Terminal"):
            console_out = gr.Code(
                elem_id="alphabox-terminal",
                show_label=False,
                language=None,
                lines=22,
                interactive=False,
            )
            with gr.Row(elem_id="alphabox-prompt-row"):
                cmd_box = gr.Textbox(
                    elem_id="alphabox-cmd-input",
                    show_label=False,
                    placeholder="alphabox> Enter a command (request ..., continue ..., status, model, key, vault, lint) or reply (1-7, y, s, n)...",
                    scale=7,
                    lines=1,
                )
                run_cmd_btn = gr.Button("Send", elem_id="alphabox-send-btn", variant="primary", scale=1)
                interrupt_btn = gr.Button("Ctrl+C", variant="secondary", scale=1)

            with gr.Accordion("How-To Guide (HOWTO.md)", open=True, elem_id="alphabox-howto-box"):
                howto_md = gr.Markdown(_load_howto_text())

        with gr.Tab("Brief & Data"):
            gr.Markdown(
                "Upload datasets (`CSV`, `Parquet`, `SQLite`, `Markdown`) into `brief/` or edit `brief/goal.md` directly before running `run` or `request`."
            )
            brief_upload = gr.File(label="Upload Data or Docs to brief/", file_count="multiple")
            goal_editor = gr.Textbox(
                label="brief/goal.md",
                placeholder="Describe what you want to build, the input dataset in brief/, and expected outputs...",
                lines=12,
            )
            save_goal_btn = gr.Button("Save brief/goal.md", variant="primary")

        with gr.Tab("Playbook & Primer"):
            gr.Markdown(
                "Customize the engineering, testing, and AIKISS runtime rules used by Anna, PO, Coder, and QA in this sandbox."
            )
            with gr.Tabs():
                with gr.Tab("PLAYBOOK.md"):
                    playbook_editor = gr.Textbox(
                        label="PLAYBOOK.md (Engineering, Testing & Vault Reuse Standards)",
                        lines=20,
                    )
                    save_playbook_btn = gr.Button("Save PLAYBOOK.md", variant="primary")
                with gr.Tab("PRIMER.md"):
                    primer_editor = gr.Textbox(
                        label="PRIMER.md (Core AIKISS Runtime Rules & File Protocol)",
                        lines=20,
                    )
                    save_primer_btn = gr.Button("Save PRIMER.md", variant="primary")

        with gr.Tab("Workspace Files"):
            files_summary_md = gr.Markdown("Workspace artifacts — loading...")
            with gr.Row():
                file_picker = gr.Dropdown(label="Select File (handoff, units, lib, tests, vault, data)", choices=[], scale=5)
                refresh_files_btn = gr.Button("Refresh Files", scale=1)
            file_viewer = gr.Code(label="File Preview", language="python", lines=24, interactive=False)

    demo.load(
        fn=on_load,
        inputs=[session_state],
        outputs=[
            session_state,
            status_md,
            goal_editor,
            playbook_editor,
            primer_editor,
            files_summary_md,
            file_picker,
            file_viewer,
            console_out,
            howto_md,
        ],
        js=TERMINAL_AUTOSCROLL_JS,
    )

    gpu_btn.click(fn=check_runtime_env, outputs=status_md)

    reset_btn.click(
        fn=on_reset_session,
        inputs=[session_state],
        outputs=[
            session_state,
            status_md,
            goal_editor,
            playbook_editor,
            primer_editor,
            console_out,
            files_summary_md,
            file_picker,
            file_viewer,
            howto_md,
        ],
    )

    restart_cli_btn.click(
        fn=on_restart_cli,
        inputs=[session_state, file_picker],
        outputs=[status_md, console_out, files_summary_md, file_picker],
    )

    download_btn.click(
        fn=_export_zip,
        inputs=[session_state],
        outputs=[download_btn],
    )

    save_goal_btn.click(
        fn=on_save_goal,
        inputs=[session_state, goal_editor],
        outputs=[status_md, files_summary_md, file_picker, file_viewer],
    )

    save_playbook_btn.click(
        fn=on_save_playbook,
        inputs=[session_state, playbook_editor, file_picker],
        outputs=[status_md, file_picker, file_viewer],
    )

    save_primer_btn.click(
        fn=on_save_primer,
        inputs=[session_state, primer_editor, file_picker],
        outputs=[status_md, file_picker, file_viewer],
    )

    brief_upload.upload(
        fn=on_upload_brief,
        inputs=[session_state, brief_upload],
        outputs=[status_md, files_summary_md, file_picker, file_viewer],
    )

    run_cmd_btn.click(
        fn=on_exec_cmd,
        inputs=[session_state, cmd_box, file_picker],
        outputs=[console_out, cmd_box, files_summary_md, file_picker, file_viewer],
    )
    cmd_box.submit(
        fn=on_exec_cmd,
        inputs=[session_state, cmd_box, file_picker],
        outputs=[console_out, cmd_box, files_summary_md, file_picker, file_viewer],
    )

    interrupt_btn.click(
        fn=on_interrupt_cli,
        inputs=[session_state, file_picker],
        outputs=[console_out, files_summary_md, file_picker],
    )

    refresh_files_btn.click(
        fn=on_refresh_files,
        inputs=[session_state, file_picker],
        outputs=[files_summary_md, file_picker, file_viewer],
    )
    file_picker.change(
        fn=on_inspect_file,
        inputs=[session_state, file_picker],
        outputs=[file_viewer],
    )

if __name__ == "__main__":
    demo.queue(default_concurrency_limit=8).launch(
        server_name="0.0.0.0",
        server_port=int(os.getenv("GRADIO_SERVER_PORT", "7860")),
        ssr_mode=False,
    )