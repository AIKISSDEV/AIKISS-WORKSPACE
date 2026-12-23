#!/usr/bin/env python3
"""Split-pane curses TUI for AIKISS: WORKSPACE: CLI (left) | Dir-grouped files + Inspector (right)."""
from __future__ import annotations

import curses
import fcntl
import os
import pty
import re
import signal
import struct
import subprocess
import sys
import termios
import textwrap
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# Customize which directories and root files appear in the file selector.
INTEREST_DIRS = ("brief", "units", "lib", "tests", "handoff", "vault")
ROOT_DOCS = ("ARCH.md", "HOWTO.md", "PLAYBOOK.md", "PRIMER.md")

MAX_PREVIEW_BYTES = 256 * 1024
MAX_PREVIEW_LINES = 1000
RECOGNIZED_SUFFIXES = {
    ".py",
    ".md",
    ".txt",
    ".json",
    ".jsonl",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".sh",
    ".rs",
    ".c",
    ".h",
    ".sql",
    ".log",
}
RECOGNIZED_FILENAMES = {"Makefile", "Dockerfile", "README", "LICENSE"}

# Matches CSI sequences: SGR (...m) vs other CSI (...other)
_CSI_RE = re.compile(r"\x1b\[([0-9;]*)([A-Za-z])")
_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_STANDALONE_PROMPT_RE = re.compile(r"^\s*AIKISS:\s*WORKSPACE>\s*$")

# Pane background color pairs
PAIR_BG_CLI = 1
PAIR_BG_FILES = 2
PAIR_BG_INSPECTOR = 3
PAIR_BG_DIVIDER = 4

# Accent pairs built on top of each pane's background
PAIR_CLI_HEADER = 5
PAIR_CLI_INPUT = 6
PAIR_FILES_HEADER = 7
PAIR_FILES_SELECTED = 8
PAIR_INSP_HEADER = 9
PAIR_INSP_GUTTER = 10

# Foreground color pairs per pane: pane_slot (0=CLI, 1=Files, 2=Inspector) * 8 + fg_idx (0..7)
PAIR_PANE_FG_BASE = 20


class PanePalette:
    def __init__(self, slot: int, bg_pair: int, header_pair: int, gutter_pair: int) -> None:
        self.slot = slot
        self.bg_pair = bg_pair
        self.header_pair = header_pair
        self.gutter_pair = gutter_pair

    def fg_attr(self, fg_idx: int) -> int:
        if not curses.has_colors():
            return 0
        return curses.color_pair(PAIR_PANE_FG_BASE + self.slot * 8 + (fg_idx % 8))


def _pick_subtle_bgs() -> tuple[int, int, int, int]:
    """Returns subtle background color indices for (cli, files, inspector, divider)."""
    if curses.COLORS >= 256:
        # Dark slate/charcoal ramp with clear subtle contrast between panes
        return 233, 236, 234, 238
    return curses.COLOR_BLACK, curses.COLOR_BLUE, curses.COLOR_BLACK, curses.COLOR_CYAN


def init_colors() -> dict[str, PanePalette]:
    cli_pal = PanePalette(0, PAIR_BG_CLI, PAIR_CLI_HEADER, PAIR_CLI_HEADER)
    files_pal = PanePalette(1, PAIR_BG_FILES, PAIR_FILES_HEADER, PAIR_FILES_HEADER)
    insp_pal = PanePalette(2, PAIR_BG_INSPECTOR, PAIR_INSP_HEADER, PAIR_INSP_GUTTER)
    palettes = {"cli": cli_pal, "files": files_pal, "inspector": insp_pal}

    if not curses.has_colors():
        return palettes

    curses.start_color()
    try:
        curses.use_default_colors()
    except curses.error:
        pass

    cli_bg, files_bg, insp_bg, div_bg = _pick_subtle_bgs()
    pane_bgs = (cli_bg, files_bg, insp_bg)

    def _safe_pair(pair_id: int, fg: int, bg: int) -> None:
        try:
            curses.init_pair(pair_id, fg, bg)
        except curses.error:
            pass

    _safe_pair(PAIR_BG_CLI, -1, cli_bg)
    _safe_pair(PAIR_BG_FILES, -1, files_bg)
    _safe_pair(PAIR_BG_INSPECTOR, -1, insp_bg)
    _safe_pair(
        PAIR_BG_DIVIDER,
        curses.COLOR_CYAN if curses.COLORS < 256 else 245,
        div_bg if curses.COLORS >= 256 else -1,
    )

    _safe_pair(PAIR_CLI_HEADER, curses.COLOR_CYAN, cli_bg)
    _safe_pair(PAIR_CLI_INPUT, curses.COLOR_GREEN, cli_bg)
    _safe_pair(PAIR_FILES_HEADER, curses.COLOR_YELLOW, files_bg)
    _safe_pair(
        PAIR_FILES_SELECTED,
        curses.COLOR_BLACK if curses.COLORS >= 256 else curses.COLOR_WHITE,
        curses.COLOR_CYAN,
    )
    _safe_pair(PAIR_INSP_HEADER, curses.COLOR_CYAN, insp_bg)
    _safe_pair(PAIR_INSP_GUTTER, curses.COLOR_CYAN, insp_bg)

    fg_map = {
        0: curses.COLOR_BLACK,
        1: curses.COLOR_RED,
        2: curses.COLOR_GREEN,
        3: curses.COLOR_YELLOW,
        4: curses.COLOR_BLUE,
        5: curses.COLOR_MAGENTA,
        6: curses.COLOR_CYAN,
        7: curses.COLOR_WHITE,
    }
    for slot, bg_val in enumerate(pane_bgs):
        for fg_idx, c_val in fg_map.items():
            _safe_pair(PAIR_PANE_FG_BASE + slot * 8 + fg_idx, c_val, bg_val)

    return palettes


def _sgr_to_attr(codes: list[int], cur_attr: int, palette: PanePalette) -> int:
    base_bg = curses.color_pair(palette.bg_pair) if curses.has_colors() else 0
    if not codes or codes == [0]:
        return base_bg

    attr = cur_attr
    for code in codes:
        if code == 0:
            attr = base_bg
        elif code == 1:
            attr |= curses.A_BOLD
        elif code == 2:
            attr |= curses.A_DIM
        elif code == 22:
            attr &= ~(curses.A_BOLD | curses.A_DIM)
        elif 30 <= code <= 37:
            attr = (attr & ~curses.A_COLOR) | palette.fg_attr(code - 30)
        elif code == 39:
            attr = (attr & ~curses.A_COLOR) | base_bg
        elif 90 <= code <= 97:
            attr = (attr & ~curses.A_COLOR) | palette.fg_attr(code - 90) | curses.A_BOLD
    return attr


def parse_ansi_spans(
    text: str,
    palette: PanePalette,
    initial_attr: int | None = None,
) -> tuple[list[tuple[str, int]], int]:
    """Converts a single line of text with ANSI SGR codes into (segment, curses_attr) spans."""
    default_attr = curses.color_pair(palette.bg_pair) if curses.has_colors() else curses.A_NORMAL
    attr = initial_attr if initial_attr is not None else default_attr
    cleaned = _OSC_RE.sub("", text)
    spans: list[tuple[str, int]] = []
    pos = 0

    for m in _CSI_RE.finditer(cleaned):
        if m.start() > pos:
            chunk = cleaned[pos : m.start()]
            if chunk:
                spans.append((chunk, attr))
        params, final_ch = m.group(1), m.group(2)
        if final_ch == "m":
            codes = [int(p) for p in params.split(";") if p.isdigit()] if params else [0]
            attr = _sgr_to_attr(codes, attr, palette)
        pos = m.end()

    if pos < len(cleaned):
        tail = cleaned[pos:]
        if tail:
            spans.append((tail, attr))

    return spans, attr


def _strip_ansi(text: str) -> str:
    cleaned = _OSC_RE.sub("", text)
    return _CSI_RE.sub("", cleaned)


def _filter_pty_lines(raw_lines: list[str]) -> list[str]:
    """Filters out standalone 'AIKISS: WORKSPACE>' prompts from PTY output while preserving command lines & outputs."""
    filtered: list[str] = []
    n = len(raw_lines)
    for idx, ln in enumerate(raw_lines):
        plain = _strip_ansi(ln)
        if _STANDALONE_PROMPT_RE.match(plain):
            if idx == n - 1:
                continue
            next_plain = _strip_ansi(raw_lines[idx + 1]).strip()
            if not next_plain or _STANDALONE_PROMPT_RE.match(next_plain) or next_plain.startswith("AIKISS: WORKSPACE>"):
                continue
        filtered.append(ln)
    return filtered


def wrap_spans(spans: list[tuple[str, int]], width: int) -> list[list[tuple[str, int]]]:
    """Wraps styled spans cleanly to `width` characters per visual row."""
    if width <= 1:
        return [[(ch, attr)] for seg, attr in spans for ch in seg]

    wrapped_rows: list[list[tuple[str, int]]] = []
    cur_row: list[tuple[str, int]] = []
    cur_len = 0

    for seg, attr in spans:
        if not seg:
            continue
        idx = 0
        while idx < len(seg):
            rem_w = width - cur_len
            if rem_w <= 0:
                wrapped_rows.append(cur_row)
                cur_row = []
                cur_len = 0
                rem_w = width
            take = seg[idx : idx + rem_w]
            cur_row.append((take, attr))
            cur_len += len(take)
            idx += len(take)

    if cur_row or not wrapped_rows:
        wrapped_rows.append(cur_row)
    return wrapped_rows


def is_recognized_text_file(path: Path) -> bool:
    if path.name in RECOGNIZED_FILENAMES:
        return True
    return path.suffix.lower() in RECOGNIZED_SUFFIXES


def collect_grouped_entries(root: Path) -> list[tuple[str, Path | None, str]]:
    """Returns flat display rows for INTEREST_DIRS and ROOT_DOCS."""
    rows: list[tuple[str, Path | None, str]] = []

    root_files = [root / name for name in ROOT_DOCS if (root / name).is_file()]
    if root_files:
        rows.append(("header", None, "docs/"))
        for p in root_files:
            rows.append(("file", p, f"  {p.name}"))

    for dname in INTEREST_DIRS:
        dpath = root / dname
        if not dpath.is_dir():
            continue
        files = [
            p
            for p in sorted(dpath.rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts and p.name != "__init__.py"
        ]
        if not files:
            continue
        rows.append(("header", None, f"{dname}/ ({len(files)})"))
        for p in files:
            rel = str(p.relative_to(dpath))
            rows.append(("file", p, f"  {rel}"))

    return rows


def load_preview_items(path: Path | None) -> list[tuple[str, str]]:
    """Returns list of (gutter_str, line_text) tuples for colored line-number rendering."""
    if path is None or not path.is_file():
        return [("", "(Select a file in the top-right pane to inspect)")]

    try:
        size = path.stat().st_size
    except OSError as exc:
        return [("!", f"[Cannot stat {path.name}: {exc}]")]

    if not is_recognized_text_file(path):
        suffix_label = path.suffix or "(no extension)"
        return [("!", f"[Skipped {path.name} — unrecognized type {suffix_label}, {size:,} bytes]")]

    if size > MAX_PREVIEW_BYTES:
        return [("!", f"[Skipped {path.name} — {size:,} bytes exceeds {MAX_PREVIEW_BYTES // 1024} KB limit]")]

    try:
        with path.open("rb") as fh:
            chunk = fh.read(MAX_PREVIEW_BYTES)
        if b"\x00" in chunk:
            return [("!", f"[Skipped {path.name} — binary data detected, {size:,} bytes]")]
        raw = chunk.decode("utf-8", errors="replace").splitlines()
    except Exception as exc:
        return [("!", f"[Error reading {path.name}: {exc}]")]

    if not raw:
        return [("", "(empty file)")]

    truncated = len(raw) > MAX_PREVIEW_LINES
    visible = raw[:MAX_PREVIEW_LINES]
    num_w = max(3, len(str(len(visible))))
    items = [(f"{idx:>{num_w}} │ ", line.expandtabs(4)) for idx, line in enumerate(visible, start=1)]
    if truncated:
        items.append(("…", f"[truncated after {MAX_PREVIEW_LINES} lines]"))
    return items


class CliPty:
    def __init__(self, cwd: Path, cols: int = 60, rows: int = 24) -> None:
        self.cwd = cwd
        self.master_fd, slave_fd = pty.openpty()
        self.set_size(cols, rows, slave_fd=slave_fd)
        env = dict(os.environ)
        env["TERM"] = "xterm-256color"
        env["PYTHONUNBUFFERED"] = "1"
        self.proc = subprocess.Popen(
            [sys.executable, "-u", str(cwd / "cli.py")],
            cwd=str(cwd),
            env=env,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            close_fds=True,
            start_new_session=True,
        )
        os.close(slave_fd)
        os.set_blocking(self.master_fd, False)
        self.buf = ""
        self.eof = False

    def is_running(self) -> bool:
        return self.proc.poll() is None and not self.eof

    def set_size(self, cols: int, rows: int, slave_fd: int | None = None) -> None:
        fd = slave_fd if slave_fd is not None else self.master_fd
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", max(4, rows), max(10, cols), 0, 0))
        except OSError:
            pass

    def poll_output(self) -> None:
        while True:
            try:
                data = os.read(self.master_fd, 4096)
            except BlockingIOError:
                break
            except OSError:
                self.eof = True
                break
            if not data:
                if self.proc.poll() is not None:
                    self.eof = True
                break
            txt = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
            self.buf = (self.buf + txt)[-140_000:]

    def send_text(self, text: str) -> None:
        if self.proc.poll() is None:
            try:
                os.write(self.master_fd, text.encode("utf-8"))
            except OSError:
                pass

    def close(self) -> None:
        try:
            if self.proc.poll() is None:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                self.proc.wait(timeout=1.5)
        except Exception:
            try:
                if self.proc.poll() is None:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
            except Exception:
                pass
        try:
            os.close(self.master_fd)
        except OSError:
            pass


def _fill_pane_bg(win: curses.window, bg_attr: int) -> None:
    h, w = win.getmaxyx()
    blank = " " * max(0, w - 1)
    for y in range(h):
        try:
            win.addnstr(y, 0, blank, max(0, w - 1), bg_attr)
        except curses.error:
            pass


def _safe_addstr(win: curses.window, y: int, x: int, text: str, attr: int = 0) -> int:
    h, w = win.getmaxyx()
    if y < 0 or y >= h or x >= w or not text:
        return x
    avail = max(0, w - x - 1)
    if avail <= 0:
        return x
    chunk = text[:avail]
    try:
        win.addnstr(y, x, chunk, avail, attr)
    except curses.error:
        pass
    return x + len(chunk)


def _draw_spans_row(win: curses.window, y: int, start_x: int, spans: list[tuple[str, int]]) -> None:
    cx = start_x
    for seg, attr in spans:
        cx = _safe_addstr(win, y, cx, seg, attr)


def _draw_pane_header(win: curses.window, title: str, active: bool, header_attr: int, bg_attr: int) -> None:
    _, w = win.getmaxyx()
    bar_text = f" {title} ".ljust(max(0, w - 1))
    attr = header_attr | (curses.A_BOLD if active else curses.A_DIM)
    _safe_addstr(win, 0, 0, bar_text, attr)
    if w > 1:
        _safe_addstr(win, 1, 0, "─" * max(0, w - 1), bg_attr | curses.A_DIM)


def _draw_middle_divider(stdscr: curses.window, x_col: int, height: int, active_cli: bool) -> None:
    div_attr = curses.color_pair(PAIR_BG_DIVIDER) if curses.has_colors() else 0
    if active_cli:
        div_attr |= curses.A_BOLD
    else:
        div_attr |= curses.A_DIM
    for y in range(height):
        try:
            stdscr.addch(y, x_col, "│", div_attr)
        except curses.error:
            pass


def _next_selectable(entries: list[tuple[str, Path | None, str]], idx: int, step: int) -> int:
    if not entries:
        return 0
    n = len(entries)
    cur = max(0, min(idx, n - 1))
    for _ in range(n):
        cur = (cur + step) % n
        if entries[cur][0] == "file":
            return cur
    return 0


def run_tui(stdscr: curses.window) -> None:
    palettes = init_colors()
    cli_pal = palettes["cli"]
    files_pal = palettes["files"]
    insp_pal = palettes["inspector"]

    cli_bg = curses.color_pair(PAIR_BG_CLI) if curses.has_colors() else 0
    files_bg = curses.color_pair(PAIR_BG_FILES) if curses.has_colors() else 0
    insp_bg = curses.color_pair(PAIR_BG_INSPECTOR) if curses.has_colors() else 0

    curses.curs_set(1)
    stdscr.nodelay(True)
    stdscr.timeout(80)

    panes = ("cli", "files", "inspector")
    focus_idx = 0
    input_line = ""
    cli_scroll = 0
    follow_cli = True

    entries = collect_grouped_entries(ROOT)
    selected_row = _next_selectable(entries, 0, 1)
    file_scroll = 0
    inspector_scroll = 0
    last_scan = 0.0

    cached_preview_key: tuple[Path | None, int, int] | None = None
    cached_preview_items: list[tuple[str, str]] = [("", "(Select a file in the top-right pane to inspect)")]

    h, w = stdscr.getmaxyx()
    divider_x = max(34, w // 2)
    left_w = divider_x
    pty_cli = CliPty(ROOT, cols=max(20, left_w - 2), rows=max(5, h - 5))

    try:
        while True:
            now = time.monotonic()
            if now - last_scan > 1.0:
                last_scan = now
                prev_path = entries[selected_row][1] if entries and selected_row < len(entries) else None
                entries = collect_grouped_entries(ROOT)
                if prev_path:
                    for i, (kind, p, _) in enumerate(entries):
                        if kind == "file" and p == prev_path:
                            selected_row = i
                            break
                if entries and entries[selected_row][0] != "file":
                    selected_row = _next_selectable(entries, selected_row, 1)

            pty_cli.poll_output()
            if not pty_cli.is_running():
                break

            nh, nw = stdscr.getmaxyx()
            if (nh, nw) != (h, w):
                h, w = nh, nw
                divider_x = max(34, w // 2)
                left_w = divider_x
                pty_cli.set_size(max(20, left_w - 2), max(5, h - 5))

            right_start = min(w - 1, divider_x + 1)
            right_w = max(12, w - right_start)
            top_h = max(6, h // 3)
            bot_h = max(4, h - top_h)

            active_pane = panes[focus_idx]
            stdscr.erase()

            # Left pane: subtle BG + wrapped colored CLI output + single docked input bar
            left_win = stdscr.derwin(h, left_w, 0, 0)
            _fill_pane_bg(left_win, cli_bg)
            cli_title = "1. CLI [INPUT ACTIVE]" if active_pane == "cli" else "1. CLI (Tab to focus)"
            _draw_pane_header(
                left_win,
                cli_title,
                active_pane == "cli",
                curses.color_pair(PAIR_CLI_HEADER) if curses.has_colors() else 0,
                cli_bg,
            )

            cli_inner_w = max(4, left_w - 2)
            cli_wrapped: list[list[tuple[str, int]]] = []
            cur_sgr: int | None = None
            display_lines = _filter_pty_lines(pty_cli.buf.splitlines())
            for raw_ln in display_lines:
                spans, cur_sgr = parse_ansi_spans(raw_ln, palette=cli_pal, initial_attr=cur_sgr)
                cli_wrapped.extend(wrap_spans(spans, cli_inner_w))

            view_h = max(1, h - 5)
            if follow_cli:
                cli_scroll = max(0, len(cli_wrapped) - view_h)
            else:
                cli_scroll = max(0, min(cli_scroll, max(0, len(cli_wrapped) - view_h)))

            for i, row_spans in enumerate(cli_wrapped[cli_scroll : cli_scroll + view_h]):
                _draw_spans_row(left_win, 2 + i, 1, row_spans)

            # Single command input bar at bottom of left pane
            prompt_y = h - 3
            input_y = h - 2
            _safe_addstr(left_win, prompt_y, 1, "─" * cli_inner_w, cli_bg | curses.A_DIM)
            prompt_prefix = "AIKISS: WORKSPACE> " if active_pane == "cli" else "cli> "
            prefix_attr = (
                (curses.color_pair(PAIR_CLI_INPUT) if curses.has_colors() else 0) | curses.A_BOLD
                if active_pane == "cli"
                else (cli_bg | curses.A_DIM)
            )
            prompt_avail = max(1, cli_inner_w - len(prompt_prefix))
            visible_input = input_line[-prompt_avail:] if len(input_line) > prompt_avail else input_line
            _safe_addstr(left_win, input_y, 1, prompt_prefix, prefix_attr)
            _safe_addstr(
                left_win,
                input_y,
                1 + len(prompt_prefix),
                visible_input,
                cli_bg | (curses.A_BOLD if active_pane == "cli" else curses.A_NORMAL),
            )

            # Middle line separator
            _draw_middle_divider(stdscr, divider_x, h, active_pane == "cli")

            # Right top (~1/3): Directory-grouped files of interest on distinct BG
            files_win = stdscr.derwin(top_h, right_w, 0, right_start)
            _fill_pane_bg(files_win, files_bg)
            _draw_pane_header(
                files_win,
                "2. Files",
                active_pane == "files",
                curses.color_pair(PAIR_FILES_HEADER) if curses.has_colors() else 0,
                files_bg,
            )
            f_view_h = max(1, top_h - 2)
            if selected_row < file_scroll:
                file_scroll = selected_row
            elif selected_row >= file_scroll + f_view_h:
                file_scroll = selected_row - f_view_h + 1
            for row_i in range(f_view_h):
                idx = file_scroll + row_i
                if idx >= len(entries):
                    break
                kind, _, label = entries[idx]
                if kind == "header":
                    attr = (curses.color_pair(PAIR_FILES_HEADER) if curses.has_colors() else files_bg) | curses.A_BOLD
                elif idx == selected_row:
                    sel_col = curses.color_pair(PAIR_FILES_SELECTED) if curses.has_colors() else curses.A_REVERSE
                    attr = sel_col | (curses.A_BOLD if active_pane == "files" else 0)
                else:
                    attr = files_bg
                _safe_addstr(files_win, 2 + row_i, 1, label, attr)

            # Right bottom (~2/3): File inspector on distinct BG with colored line numbers
            insp_win = stdscr.derwin(bot_h, right_w, top_h, right_start)
            _fill_pane_bg(insp_win, insp_bg)
            sel_path = entries[selected_row][1] if entries and selected_row < len(entries) else None
            insp_title = f"3. {sel_path.relative_to(ROOT)}" if sel_path else "3. Inspector"
            _draw_pane_header(
                insp_win,
                insp_title,
                active_pane == "inspector",
                curses.color_pair(PAIR_INSP_HEADER) if curses.has_colors() else 0,
                insp_bg,
            )

            if sel_path and sel_path.is_file():
                st = sel_path.stat()
                preview_key: tuple[Path | None, int, int] | None = (sel_path, st.st_size, st.st_mtime_ns)
            else:
                preview_key = (sel_path, -1, -1)

            if preview_key != cached_preview_key:
                cached_preview_key = preview_key
                cached_preview_items = load_preview_items(sel_path)

            insp_inner_w = max(6, right_w - 2)
            insp_rows: list[tuple[str, str, bool]] = []
            gutter_attr = (curses.color_pair(PAIR_INSP_GUTTER) if curses.has_colors() else insp_bg) | curses.A_DIM
            for gutter, body in cached_preview_items:
                if not gutter:
                    chunks = textwrap.wrap(
                        body,
                        width=insp_inner_w,
                        replace_whitespace=False,
                        drop_whitespace=False,
                    ) or [""]
                    for ch_i, chunk in enumerate(chunks):
                        insp_rows.append(("", chunk, ch_i == 0))
                    continue

                g_len = min(len(gutter), max(1, insp_inner_w // 2))
                body_w = max(2, insp_inner_w - g_len)
                chunks = [body[i : i + body_w] for i in range(0, len(body), body_w)] or [""]
                cont_gutter = " " * max(0, g_len - 2) + "↳ "
                for ch_i, chunk in enumerate(chunks):
                    insp_rows.append((gutter[:g_len] if ch_i == 0 else cont_gutter[:g_len], chunk, ch_i == 0))

            i_view_h = max(1, bot_h - 2)
            inspector_scroll = max(0, min(inspector_scroll, max(0, len(insp_rows) - i_view_h)))
            for row_i in range(i_view_h):
                l_idx = inspector_scroll + row_i
                if l_idx >= len(insp_rows):
                    break
                gutter, chunk, is_first = insp_rows[l_idx]
                x_pos = 1
                if gutter:
                    g_attr = gutter_attr if is_first else (insp_bg | curses.A_DIM)
                    x_pos = _safe_addstr(insp_win, 2 + row_i, x_pos, gutter, g_attr)
                body_attr = insp_bg | (curses.A_NORMAL if is_first else curses.A_DIM)
                _safe_addstr(insp_win, 2 + row_i, x_pos, chunk, body_attr)

            # Place hardware cursor clearly on the active target
            if active_pane == "cli":
                cur_x = min(left_w - 2, 1 + len(prompt_prefix) + len(visible_input))
                stdscr.move(input_y, cur_x)
            elif active_pane == "files":
                stdscr.move(min(top_h - 1, 2 + max(0, selected_row - file_scroll)), right_start + 1)
            else:
                stdscr.move(min(h - 1, top_h + 2), right_start + 1)

            stdscr.refresh()

            try:
                ch = stdscr.getch()
            except curses.error:
                ch = -1
            if ch == -1:
                continue

            if ch == 9:  # Tab
                focus_idx = (focus_idx + 1) % len(panes)
                continue
            if ch == curses.KEY_BTAB:  # Shift+Tab
                focus_idx = (focus_idx - 1) % len(panes)
                continue

            if active_pane == "cli":
                if ch in (10, 13):  # Enter
                    cmd = input_line
                    pty_cli.send_text(cmd + "\n")
                    input_line = ""
                    follow_cli = True
                    if cmd.strip().lower() in ("exit", "quit"):
                        # Give cli.py a brief moment to exit cleanly, then close TUI
                        deadline = time.monotonic() + 0.5
                        while time.monotonic() < deadline:
                            pty_cli.poll_output()
                            if not pty_cli.is_running():
                                break
                            time.sleep(0.02)
                        break
                elif ch == 3:  # Ctrl+C -> send interrupt to CLI PTY
                    pty_cli.send_text("\x03")
                elif ch in (curses.KEY_BACKSPACE, 127, 8):
                    input_line = input_line[:-1]
                elif ch == curses.KEY_PPAGE:
                    follow_cli = False
                    cli_scroll = max(0, cli_scroll - view_h)
                elif ch == curses.KEY_NPAGE:
                    cli_scroll += view_h
                    if cli_scroll >= max(0, len(cli_wrapped) - view_h):
                        follow_cli = True
                elif 32 <= ch <= 126:
                    input_line += chr(ch)
            elif active_pane == "files":
                if ch == curses.KEY_UP:
                    selected_row = _next_selectable(entries, selected_row, -1)
                    inspector_scroll = 0
                elif ch == curses.KEY_DOWN:
                    selected_row = _next_selectable(entries, selected_row, 1)
                    inspector_scroll = 0
                elif ch in (10, 13):
                    focus_idx = 2
                    inspector_scroll = 0
            elif active_pane == "inspector":
                if ch == curses.KEY_UP:
                    inspector_scroll = max(0, inspector_scroll - 1)
                elif ch == curses.KEY_DOWN:
                    inspector_scroll += 1
                elif ch == curses.KEY_PPAGE:
                    inspector_scroll = max(0, inspector_scroll - i_view_h)
                elif ch == curses.KEY_NPAGE:
                    inspector_scroll += i_view_h
    finally:
        pty_cli.close()


def main() -> None:
    curses.wrapper(run_tui)


if __name__ == "__main__":
    main()