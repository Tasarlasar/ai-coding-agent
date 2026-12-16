"""Drive the IDE in a real headless Chromium and save screenshots.

Run: .venv/bin/python scripts/ui_check.py
Playwright lives outside the repo (/tmp/ui-venv). If no browser can be driven, the script says so and
exits 0 with the list of things that stay unverified.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMAGES = Path(os.getenv("CIRO_UI_IMAGES") or os.getenv("AIVAR_UI_IMAGES") or ROOT / "docs" / "images")
VENV = Path("/tmp/ui-venv")
UNVERIFIED = ("editor interactions, terminal rendering, theme toggle, shortcuts, diff hunk buttons, "
              "graph rendering")


def ensure_playwright() -> str | None:
    """Return a python executable that can import playwright and launch chromium, else None."""
    py = VENV / "bin" / "python"
    try:
        if not py.exists():
            subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True, capture_output=True)
        if subprocess.run([str(py), "-c", "import playwright"], capture_output=True, check=False).returncode != 0:
            subprocess.run([str(py), "-m", "pip", "install", "-q", "playwright"], check=True, capture_output=True)
        probe = ("from playwright.sync_api import sync_playwright\n"
                 "with sync_playwright() as p:\n    p.chromium.launch().close()\n")
        if subprocess.run([str(py), "-c", probe], capture_output=True, check=False).returncode != 0:
            subprocess.run([str(VENV / "bin" / "playwright"), "install", "chromium"], check=True, capture_output=True)
            if subprocess.run([str(py), "-c", probe], capture_output=True, check=False).returncode != 0:
                return None
        return str(py)
    except (subprocess.CalledProcessError, OSError):
        return None


CHILD = r'''
import json, pathlib, re, subprocess, sys
from playwright.sync_api import sync_playwright
url, images = sys.argv[1], sys.argv[2]
results = []
def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL") + ": " + name + (" " + str(detail) if detail else ""))
with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page(viewport={"width": 1280, "height": 800})
    console, hosts = [], set()
    page.on("console", lambda m: console.append((m.type, m.text)))
    page.on("pageerror", lambda e: console.append(("pageerror", str(e) + " @ " + str(getattr(e, "stack", ""))[:300])))
    page.on("request", lambda r: hosts.add(re.sub(r"^\w+://([^/:]+).*", r"\1", r.url)))
    page.goto(url)
    page.wait_for_selector("body[data-editor=ready]", timeout=20000)
    check("editor module loaded", True)
    page.wait_for_selector("[data-testid=welcome]")
    check("welcome page shows on first open with walkthrough steps", page.locator("[data-testid=welcome] .w-card").count() >= 3 and "Recent" in page.inner_text("[data-testid=welcome]"))
    page.click("[data-testid=welcome] .w-card[data-step=settings] button"); page.wait_for_selector("#settings-search")
    check("a walkthrough step opens the Settings editor", page.locator("[data-testid=welcome]").count() == 0)
    page.click(".ab-item[data-view=explorer]"); page.wait_for_selector("#side .node")
    # ---- layout shell: sash resize, view switching, themes, persistence ----
    px = lambda sel, var: page.evaluate("([s, v]) => parseFloat(document.querySelector(s).style.getPropertyValue(v))", [sel, var])
    w0 = px("#app", "--side-w")
    box = page.locator("#sash-side").bounding_box()
    page.mouse.move(box["x"] + 2, 300); page.mouse.down(); page.mouse.move(box["x"] + 92, 300, steps=5); page.mouse.up()
    w1 = px("#app", "--side-w")
    check("dragging the side bar sash widens it", w1 >= w0 + 80, (w0, w1))
    page.mouse.move(box["x"] + 92, 300); page.mouse.down(); page.mouse.move(0, 300, steps=5); page.mouse.up()
    check("side bar width has a minimum", px("#app", "--side-w") == 170, px("#app", "--side-w"))
    page.mouse.move(170 + 48, 300); page.mouse.down(); page.mouse.move(1270, 300, steps=5); page.mouse.up()
    check("side bar width has a maximum of half the window", px("#app", "--side-w") == 640, px("#app", "--side-w"))
    page.dblclick("#sash-side"); check("double click resets the side bar width", px("#app", "--side-w") == 260)
    page.focus("#sash-side"); page.keyboard.press("ArrowRight")
    check("arrow keys resize a focused sash", px("#app", "--side-w") == 276, px("#app", "--side-w"))
    pbox = page.locator("#sash-panel").bounding_box(); h0 = px("#app", "--panel-h")
    page.mouse.move(pbox["x"] + 300, pbox["y"] + 2); page.mouse.down(); page.mouse.move(pbox["x"] + 300, pbox["y"] - 58, steps=5); page.mouse.up()
    check("dragging the panel sash makes the panel taller", px("#app", "--panel-h") >= h0 + 55, (h0, px("#app", "--panel-h")))
    page.click(".ab-item[data-view=search]"); page.wait_for_selector(".sr-input")
    check("activity bar switches to Search", page.get_attribute(".ab-item[data-view=search]", "aria-selected") == "true")
    page.click(".ab-item[data-view=scm]"); page.wait_for_selector("text=Open Changes panel")
    page.click(".ab-item[data-view=explorer]"); page.wait_for_selector("#side .node")
    page.click(".ab-item[data-view=explorer]")
    check("clicking the active item collapses the side bar", page.locator("#app.side-hidden").count() == 1)
    page.click(".ab-item[data-view=explorer]"); check("clicking again restores it", page.locator("#app.side-hidden").count() == 0)
    page.keyboard.press("Control+b"); check("Ctrl+B toggles the side bar", page.locator("#app.side-hidden").count() == 1)
    page.keyboard.press("Control+b")
    for name in ("Terminal", "Problems", "Output", "Changes", "Factory"):
        page.click(f".ptab:text-is('{name}')")
        check(f"panel tab {name} shows its panel", page.locator(f"#panel-{name.lower()}:not(.hidden)").count() == 1)
    page.click(".ptab:text-is('Problems')")
    page.click(".ab-item[data-view=chat]"); check("Agent Chat item hides the chat side bar", page.locator("#app.chat-hidden").count() == 1)
    page.click(".ab-item[data-view=chat]")
    check("activity bar and panel have aria roles", page.locator("#rail[role=tablist] [role=tab]").count() >= 6 and page.locator("#bottom-tabs[role=tablist] [role=tab]").count() == 5)
    page.keyboard.press("Control+P"); page.wait_for_selector(".palette-item"); page.keyboard.type("app.py"); page.keyboard.press("Enter")
    page.wait_for_selector(".monaco-editor .view-line", timeout=15000)   # Monaco builds its view when a model is attached
    token = lambda n: page.evaluate("(n) => { const d = document.createElement('div'); d.style.background = 'var(' + n + ')'; document.body.append(d); const c = getComputedStyle(d).backgroundColor; d.remove(); return c; }", n)
    monaco_bg = lambda: page.evaluate("() => getComputedStyle(document.querySelector('.monaco-editor-background')).backgroundColor")
    dark_bg = token("--vscode-editor-background")
    check("Dark Modern is the default theme", page.evaluate("document.documentElement.dataset.theme") == "dark" and dark_bg == "rgb(31, 31, 31)", dark_bg)
    check("Monaco follows the Dark Modern token", monaco_bg() == dark_bg, (monaco_bg(), dark_bg))
    page.click("#btn-theme"); page.wait_for_timeout(300)
    light_bg = token("--vscode-editor-background")
    check("Light Modern changes the tokens and Monaco", light_bg == "rgb(255, 255, 255)" and monaco_bg() == light_bg, (light_bg, monaco_bg()))
    page.screenshot(path=images + "/ide-light.png")
    page.reload(); page.wait_for_selector("body[data-editor=ready]", timeout=20000)
    check("theme persists across reload", page.evaluate("document.documentElement.dataset.theme") == "light")
    check("welcome page does not reappear after the first open", page.locator("[data-testid=welcome]").count() == 0)
    check("side bar width persists across reload", px("#app", "--side-w") == 276, px("#app", "--side-w"))
    check("panel size and tab persist across reload", px("#app", "--panel-h") >= h0 + 55 and page.get_attribute(".ptab[data-panel=problems]", "aria-selected") == "true")
    page.click("#btn-theme"); page.click(".ptab:text-is('Terminal')"); page.wait_for_timeout(200)
    page.keyboard.press("Control+Shift+P"); page.wait_for_selector(".palette-list")
    check("command palette opens with Ctrl+Shift+P", page.locator(".palette-item").count() > 3)
    page.keyboard.press("Escape")
    page.keyboard.press("Control+P"); page.wait_for_selector(".palette-item")
    page.keyboard.type("app.py"); page.keyboard.press("Enter")
    page.wait_for_selector(".monaco-editor .view-line", timeout=15000)
    page.wait_for_timeout(1500)
    spans = page.locator(".monaco-editor [class*=mtk]").count()
    check("quick open shows file with highlighted tokens", spans > 5, spans)
    page.click("#bottom-close")
    page.screenshot(path=images + "/ide-editor.png")
    page.click("#btn-theme"); theme = page.evaluate("document.documentElement.dataset.theme")
    page.click("#btn-theme")
    check("theme toggle changes data-theme", theme in ("light", "dark") and theme != page.evaluate("document.documentElement.dataset.theme"))
    # ---- command palette, quick open, search, notifications, zen mode, view shortcuts ----
    pos = lambda: page.inner_text("[data-item=pos]")
    def wait_pos(prefix):
        for _ in range(50):
            if page.locator("[data-item=pos]").count() and pos().startswith(prefix): return
            page.wait_for_timeout(100)
    page.keyboard.press("Control+Shift+P"); page.wait_for_selector(".qp-input")
    check("palette lists commands with keybinding hints", page.locator(".palette-item").count() > 10 and page.locator(".palette-item .pi-keys").count() >= 5)
    page.keyboard.type("togsid")
    check("palette fuzzy matches and highlights the letters", page.locator(".palette-item").first.inner_text().startswith("View: Toggle Side Bar") and page.locator(".palette-item .hl").count() >= 2)
    page.keyboard.press("Enter")
    check("running a palette command works", page.locator("#app.side-hidden").count() == 1)
    page.keyboard.press("Control+b")
    page.keyboard.press("Control+Shift+P"); page.wait_for_selector(".qp-input")
    check("recently used commands are listed first", page.locator(".palette-item .pi-label").first.inner_text() == "View: Toggle Side Bar" and "recently used" in page.locator(".palette-item").first.inner_text())
    page.keyboard.press("Escape")
    page.keyboard.press("Control+P"); page.wait_for_selector(".qp-input"); page.keyboard.type("apy")
    check("quick open fuzzy matches file paths", page.locator(".palette-item").first.inner_text().startswith("src/app.py") and page.locator(".palette-item .hl").count() >= 2)
    page.keyboard.press("Escape"); page.wait_for_selector(".qp-input", state="detached")
    page.keyboard.press("Control+P"); page.wait_for_selector(".qp-input"); page.keyboard.type("app.py:4"); page.keyboard.press("Enter")
    wait_pos("Ln 4")
    check("quick open name:line jumps to the line", pos().startswith("Ln 4"), pos())
    page.keyboard.press("Control+P"); page.wait_for_selector(".qp-input"); page.keyboard.type(":2"); page.keyboard.press("Enter")
    wait_pos("Ln 2")
    check("quick open :line goes to a line in the active file", pos().startswith("Ln 2"), pos())
    page.keyboard.press("Control+Shift+F"); page.wait_for_selector(".sr-input")
    check("Ctrl+Shift+F opens Search with the query focused", page.evaluate("document.activeElement.getAttribute('aria-label')") == "Search query")
    page.keyboard.type("add"); page.wait_for_selector(".sr-match", timeout=5000)
    check("search lists matches grouped by file", page.locator(".sr-file .sr-name:text-is('app.py')").count() == 1 and page.locator(".sr-match mark").count() >= 3 and "results in" in page.inner_text(".sr-summary"), page.inner_text(".sr-summary"))
    n_all = page.locator(".sr-match").count()
    page.keyboard.press("Alt+c"); page.wait_for_timeout(700)
    check("Alt+C toggles Match Case", page.get_attribute(".sr-toggle[data-opt=case]", "aria-pressed") == "true" and page.locator(".sr-match").count() < n_all, (n_all, page.locator(".sr-match").count(), page.get_attribute(".sr-toggle[data-opt=case]", "aria-pressed")))
    page.keyboard.press("Alt+c")
    page.fill(".sr-input >> nth=0", "(add"); page.keyboard.press("Alt+r"); page.wait_for_selector(".sr-error", timeout=5000)
    check("an invalid regular expression is reported", page.get_attribute(".sr-toggle[data-opt=regex]", "aria-pressed") == "true" and "regular expression" in page.inner_text(".sr-error"))
    page.fill(".sr-input >> nth=0", "def\\s+ad+"); page.wait_for_selector(".sr-match", timeout=5000)
    check("regex search finds the definition", page.locator(".sr-match[data-line='1']").count() >= 1)
    page.keyboard.press("Alt+r")
    page.fill(".sr-input >> nth=0", "add"); page.fill(".sr-input >> nth=1", "*.md"); page.wait_for_selector(".sr-empty", timeout=5000)
    check("files-to-include filters the results", page.locator(".sr-file").count() == 0)
    page.fill(".sr-input >> nth=1", "*.py"); page.wait_for_selector(".sr-match", timeout=5000)
    page.click(".sr-match[data-line='6']")
    wait_pos("Ln 6")
    check("clicking a result opens the file at the match", pos().startswith("Ln 6") and "selected" in pos(), pos())
    page.fill(".sr-input >> nth=1", ""); page.fill(".sr-input >> nth=0", "")
    page.keyboard.press("Control+Shift+G"); page.wait_for_selector("text=Open Changes panel")
    check("Ctrl+Shift+G shows Source Control", page.get_attribute(".ab-item[data-view=scm]", "aria-selected") == "true")
    page.keyboard.press("Control+Shift+E"); page.wait_for_selector("#side .node")
    check("Ctrl+Shift+E shows the Explorer", page.get_attribute(".ab-item[data-view=explorer]", "aria-selected") == "true")
    was_open = page.locator("#bottom.collapsed").count() == 0
    page.keyboard.press("Control+j"); check("Ctrl+J toggles the panel", (page.locator("#bottom.collapsed").count() == 0) != was_open)
    page.keyboard.press("Control+j"); check("Ctrl+J toggles the panel back", (page.locator("#bottom.collapsed").count() == 0) == was_open)
    page.keyboard.press("Control+k"); page.keyboard.press("z")
    check("Ctrl+K Z enters zen mode", page.locator("#app.zen").count() == 1 and not page.is_visible("#rail") and not page.is_visible("#statusbar") and page.locator(".toast.info:has-text('Zen Mode')").count() == 1)
    page.keyboard.press("Escape"); page.keyboard.press("Escape")
    check("Escape twice leaves zen mode", page.locator("#app.zen").count() == 0 and page.is_visible("#rail"))
    check("the status bar bell counts notifications", page.inner_text("[data-item=bell]").strip() not in ("", "0"), page.inner_text("[data-item=bell]"))
    page.click(".toast.info .toast-close"); check("a toast can be dismissed", page.locator(".toast.info:has-text('Zen Mode')").count() == 0)
    page.click("[data-item=bell]"); page.wait_for_selector(".notif-center .nc-item")
    check("the bell opens the notification list", "Zen Mode" in page.inner_text(".notif-center"))
    page.click(".notif-center >> text=Clear All"); check("Clear All empties the list", page.locator(".nc-item").count() == 0)
    page.click(".notif-center [aria-label='Close notifications']")
    check("the progress bar is idle", page.locator("#progress.hidden").count() == 1 and page.get_attribute("#progress", "role") == "progressbar")
    page.screenshot(path=images + "/ide-search.png")
    page.keyboard.press("Control+Shift+p"); page.wait_for_selector(".qi-item, .palette-item, [role=option]", timeout=5000)
    page.keyboard.type("theme"); page.wait_for_timeout(300)
    page.screenshot(path=images + "/ide-palette.png")
    page.keyboard.press("Escape"); page.wait_for_timeout(200)
    # terminal
    page.keyboard.press("Control+`"); page.click("text=Allow once", timeout=10000)  # shell permission is "ask"
    page.wait_for_selector(".xterm-screen", timeout=15000)
    page.wait_for_timeout(1500); page.click(".xterm-screen"); page.keyboard.type("echo UI_$((20+22))\n"); page.wait_for_timeout(1500)
    rows = page.locator(".xterm-rows").inner_text()
    check("terminal renders shell output", "UI_42" in rows, rows[-60:].replace("\n", " "))
    page.click("#bottom-close")
    # chat: control-only input, #chips, model picker, inline permission cards, tool cards, diff cards with hunk accept/reject
    check("model picker lists default", page.locator("#chat-model option").first.inner_text() == "default" and page.locator("#chat-model").is_visible())
    n_msgs = page.locator("#chat-log .msg.user").count()
    page.fill("#chat-input", "\u0012\u0003"); page.focus("#chat-input"); page.keyboard.press("Enter"); page.wait_for_timeout(300)
    check("control-character-only input is ignored with a hint", page.locator("#chat-log .msg.user").count() == n_msgs and "control characters" in page.inner_text("#chat-hint") and page.input_value("#chat-input") == "")
    page.fill("#chat-input", "create notes #app"); page.focus("#chat-input")
    page.wait_for_selector(".sg-item[data-path='src/app.py']", timeout=10000)
    check("typing # offers workspace files", page.locator(".sg-item").count() >= 1)
    page.keyboard.press("Enter")
    page.wait_for_selector("[data-testid=chat-chip]")
    check("picking a suggestion makes a removable chip", page.inner_text("[data-testid=chat-chip]").strip() == "#src/app.py" and page.input_value("#chat-input").strip() == "create notes")
    page.click("#chat-send")
    page.wait_for_selector("[data-testid=permission-card]", timeout=15000)
    check("permission prompt is an inline card in the chat, not a modal", page.locator("#chat-log [data-testid=permission-card]").count() == 1 and page.locator(".dialog").count() == 0)
    check("permission card shows the prompt, buttons and a countdown", "write_file" in page.inner_text("[data-testid=permission-card] .perm-prompt") and all(page.locator(f"[data-testid=permission-card] {b}").count() == 1 for b in (".perm-yes", ".perm-always", ".perm-no")) and "auto-deny in" in page.inner_text(".perm-left"))
    resolved = lambda: page.locator(".msg.perm.resolved.allowed").count()
    base = resolved()   # the terminal's shell permission was answered in this log too
    rid = page.get_attribute("[data-testid=permission-card]", "data-request")
    page.click(f"[data-request='{rid}'] .perm-yes"); page.wait_for_selector(f"[data-request='{rid}'].resolved", timeout=5000)
    check("an answered permission collapses to one line", resolved() == base + 1 and page.locator(f"[data-request='{rid}'] .perm-yes").count() == 0)
    page.wait_for_selector("[data-testid=permission-card] .perm-yes", timeout=15000)
    page.focus("[data-testid=permission-card]"); page.keyboard.press("Enter")
    page.wait_for_selector("text=Finished", timeout=20000)
    check("Enter on a focused permission card allows once", resolved() == base + 2)
    check("chat streamed tool calls and answer", page.locator(".msg.tool").count() >= 3 and "notes.txt" in page.text_content("#chat-log"))
    check("tool calls sit in a collapsed 'Worked for N steps' group", page.locator("details.steps:not([open])").count() == 1 and "Worked for" in page.inner_text("details.steps summary"))
    page.click("details.steps summary"); page.wait_for_selector(".msg.tool.ok .tool-head")
    check("tool cards are collapsed until clicked and show a status", page.locator(".msg.tool .tool-body.hidden").count() >= 3 and page.locator(".msg.tool.ok").count() >= 3)
    page.click(".msg.tool.ok .tool-head >> nth=1"); check("clicking a tool card shows its result", page.locator(".msg.tool .tool-body:not(.hidden) .tool-out").count() == 1)
    check("user message shows its context chip", "#src/app.py" in page.inner_text("#chat-log .msg.user >> nth=-1"))
    while page.locator(".toast .toast-close").count(): page.locator(".toast .toast-close").first.click(); page.wait_for_timeout(100)
    page.screenshot(path=images + "/ide-chat.png")
    page.wait_for_selector("[data-testid=diff-card]", timeout=10000)
    notes = pathlib.Path(sys.argv[3]) / "notes.txt"
    check("write and edit produce diff cards with Accept/Reject", page.locator("[data-testid=diff-card]").count() == 2 and page.locator("[data-testid=diff-card] .hk-reject").count() >= 2)
    check("supervised mode applied the write already", notes.read_text() == "line one\nline 2\n")
    page.click("[data-change] >> nth=0 >> .hk-accept"); page.wait_for_selector("[data-testid=diff-card]:nth-of-type(1) .pill:has-text('accepted'), [data-testid=diff-card] .pill:has-text('accepted')")
    check("accepting a hunk keeps the file", notes.read_text() == "line one\nline 2\n")
    page.click("[data-testid=diff-card] >> nth=1 >> .hk-reject"); page.wait_for_selector("[data-testid=diff-card] .pill:has-text('rejected')", timeout=10000)
    check("rejecting a hunk in the card reverts the file on disk", notes.read_text() == "line one\nline two\n", notes.read_text())
    page.keyboard.press("Control+`"); page.click(".ptab[data-panel=changes]"); page.wait_for_selector("#panel-changes .list-item")
    page.click("#panel-changes .list-item >> nth=0"); page.wait_for_selector("#view .hunk")
    check("diff view lists hunks with accept/reject", page.locator("#view .hunk button:has-text('Reject')").count() >= 1)
    page.click("#view .hunk button:has-text('Reject') >> nth=0"); page.wait_for_timeout(1200)
    check("hunk reject updates the state", page.locator("#view .hunk .pill:has-text('rejected')").count() == 1, page.locator(".toast").all_inner_texts())
    page.click(".ptab[data-panel=output]"); page.select_option("#output-channel", "Agent")
    check("Output panel shows the agent channel", "write_file" in page.inner_text("[data-testid=output-log]") and "task started" in page.inner_text("[data-testid=output-log]"))
    page.click("#bottom-close")
    # ---- explorer: icons, context menu, inline create, F2 rename, drag and drop, delete, persistence, polling ----
    if page.locator("#side .tree").count() == 0:
        page.click(".ab-item[data-view=explorer]")
    node = lambda p_: f".node[data-path='{p_}']"
    page.wait_for_selector(node("src"))
    if page.locator(node("src/app.py")).count() == 0:
        page.click(node("src")); page.wait_for_selector(node("src/app.py"))
    check("explorer shows file-type icons", page.locator(node("src/app.py") + " svg.fi-py").count() == 1 and page.locator(node("README.md") + " svg.fi-readme").count() == 1 and page.locator(node("src") + " svg.fi-src").count() == 1)
    page.click(node("src"), button="right"); page.wait_for_selector(".ctx-menu")
    labels = page.locator(".ctx-item").all_inner_texts()
    check("right click opens a context menu with file operations", all(any(w in l for l in labels) for w in ("New File", "New Folder", "Rename", "Delete", "Copy Path", "Copy Relative Path")), labels)
    page.keyboard.press("Escape"); check("Esc closes the context menu", page.locator(".ctx-menu").count() == 0)
    page.click(node("src"), button="right"); page.click(".ctx-item:has-text('New File')")
    page.wait_for_selector(".inline-input:focus"); page.keyboard.type("bad/name"); page.wait_for_selector(".inline-error:not(.hidden)")
    check("inline input rejects slashes", "slash" in page.locator(".inline-error").inner_text())
    page.fill(".inline-input", "util.py"); page.keyboard.press("Enter")
    page.wait_for_selector(node("src/util.py"))
    check("inline new file is created and shown", page.locator("#side " + node("src/util.py")).count() == 1)
    page.click(node("src"), button="right"); page.click(".ctx-item:has-text('New Folder')")
    page.wait_for_selector(".inline-input:focus"); page.keyboard.type("pkg"); page.keyboard.press("Enter")
    page.wait_for_selector(node("src/pkg"))
    check("inline new folder is created", True)
    page.click(node("src/util.py")); page.wait_for_selector(".tab.active:has-text('util.py')")
    page.keyboard.press("F2"); page.wait_for_selector(".inline-input:focus")
    sel = page.evaluate("() => { const i = document.querySelector('.inline-input'); return [i.selectionStart, i.selectionEnd, i.value]; }")
    check("F2 rename preselects the name without extension", sel == [0, 4, "util.py"], sel)
    page.fill(".inline-input", "helpers.py"); page.keyboard.press("Enter")
    page.wait_for_selector(node("src/helpers.py"))
    check("rename updates the tree and retargets the open tab", page.locator(node("src/util.py")).count() == 0 and page.locator(".tab:has-text('helpers.py')").count() == 1 and page.locator(".tab:has-text('util.py')").count() == 0)
    page.drag_and_drop(node("src/helpers.py"), node("src/pkg"))
    page.wait_for_selector(node("src/pkg/helpers.py"), timeout=5000)
    check("drag and drop moves a file into a folder", page.locator(node("src/helpers.py")).count() == 0 and page.locator(".tab:has-text('helpers.py')").count() == 1)
    page.drag_and_drop(node("src/pkg"), node("src/pkg"))
    check("a folder cannot be dropped on itself", page.locator(node("src/pkg")).count() == 1 and not page.locator(".toast.error").count())
    if page.get_attribute(node("src/pkg"), "aria-expanded") != "true":
        page.click(node("src/pkg"))   # the self drop ends in a click, which toggles the folder
    page.wait_for_selector(node("src/pkg") + "[aria-expanded=true]")
    page.reload(); page.wait_for_selector("body[data-editor=ready]", timeout=20000); page.wait_for_selector(node("src/pkg/helpers.py"))
    check("expanded folders persist across reload", True)
    page.click(node("src/pkg/helpers.py")); page.keyboard.press("Delete")
    page.wait_for_selector("[data-testid=confirm-delete]")
    check("delete asks for confirmation", "cannot be undone" in page.locator(".dialog").inner_text())
    page.click("[data-testid=confirm-delete]"); page.wait_for_selector(node("src/pkg/helpers.py"), state="detached")
    check("delete removes the node and closes its tab", page.locator(".tab:has-text('helpers.py')").count() == 0)
    (pathlib.Path(sys.argv[3]) / "src" / "external.txt").write_text("hi")
    page.wait_for_selector(node("src/external.txt"), timeout=8000)
    check("external file changes appear through polling", True)
    page.screenshot(path=images + "/ide-explorer.png")
    # ---- editor groups: tabs, preview, dirty, save, split, keys, breadcrumbs, persistence ----
    mod = "Meta" if page.evaluate("navigator.platform").startswith("Mac") else "Control"
    app_py = pathlib.Path(sys.argv[3]) / "src" / "app.py"
    page.click(".ab-item[data-view=explorer]") if page.locator("#side .tree").count() == 0 else None
    for _ in range(12):
        if page.locator(".tab").count() == 0: break
        page.keyboard.press("Control+w"); page.wait_for_timeout(120)
    check("Ctrl+W closes every clean tab and shows the empty state", page.locator(".tab").count() == 0 and page.locator("#empty-editor:not(.hidden)").count() == 1)
    page.click(node("src/app.py")); page.wait_for_selector(".tab.preview:has-text('app.py')")
    check("single click opens an italic preview tab", page.evaluate("getComputedStyle(document.querySelector('.tab.preview .tname')).fontStyle") == "italic")
    page.click(node("README.md")); page.wait_for_selector(".tab.preview:has-text('README.md')")
    check("the next preview replaces the previous one", page.locator(".tab").count() == 1)
    page.dblclick(node("src/app.py")); page.wait_for_selector(".tab:has-text('app.py')")
    check("double click pins the file", page.locator(".tab.preview").count() == 0 and page.locator(".tab").count() == 1)
    page.click(node("README.md")); page.wait_for_selector(".tab.preview:has-text('README.md')")
    page.dblclick(".tab:has-text('README.md')")
    check("double click on a tab pins it", page.locator(".tab.preview").count() == 0 and page.locator(".tab").count() == 2)
    check("tabs have close buttons", page.locator(".tab .x").count() == 2)
    page.click(".tab:has-text('app.py')"); page.wait_for_selector(".monaco-editor .view-line")
    check("breadcrumbs show the path", page.locator(".egroup.focused .crumb").all_inner_texts() == ["src", "app.py"], page.locator(".crumb").all_inner_texts())
    page.click(".egroup.focused .crumb:has-text('src')"); page.wait_for_selector(".palette-item")
    check("a breadcrumb folder opens a pick list of its files", page.locator(".palette-item:has-text('src/app.py')").count() == 1)
    page.keyboard.press("Escape")
    check("the minimap is shown", page.locator(".egroup.focused .minimap").count() >= 1)
    model_line = lambda n: page.evaluate("(n) => window.monaco.editor.getModels().find((m) => m.uri.path.endsWith('/src/app.py')).getLineContent(n)", n)
    def goto(n):
        page.keyboard.press("Control+g"); page.wait_for_selector(".quick-input-widget:not([style*='display: none'])"); page.keyboard.type(str(n)); page.keyboard.press("Enter"); page.wait_for_timeout(150)
    page.click(".egroup.focused .view-lines"); goto(1); page.keyboard.type("# edit\n")
    page.wait_for_selector(".tab.dirty:has-text('app.py')")
    check("typing marks the tab dirty with a dot", page.evaluate("getComputedStyle(document.querySelector('.tab.dirty .dot')).display") == "block")
    pos = lambda: page.inner_text("[data-item=pos]")
    def wait_pos(prefix):
        for _ in range(50):
            if page.locator("[data-item=pos]").count() and pos().startswith(prefix): return
            page.wait_for_timeout(100)
    check("status bar shows Ln/Col, language, encoding and EOL", pos().startswith("Ln 2, Col 1") and page.inner_text("[data-item=lang]") == "Python"
          and page.inner_text("[data-item=enc]") == "UTF-8" and page.inner_text("[data-item=eol]") == "LF", pos())
    page.keyboard.press(mod + "+/"); check("Ctrl+/ toggles a line comment", model_line(2).startswith("# def"), model_line(2))
    page.keyboard.press(mod + "+/"); check("Ctrl+/ again removes it", model_line(2).startswith("def"), model_line(2))
    page.keyboard.press("Alt+ArrowUp"); check("Alt+Up moves the line up", model_line(1).startswith("def") and model_line(2).startswith("# edit"), (model_line(1), model_line(2)))
    page.keyboard.press("Alt+ArrowDown")
    page.click(".egroup.focused .view-line >> nth=3", modifiers=["Alt"]); page.wait_for_timeout(200)
    check("Alt+click adds a second cursor", "2 selections" in pos(), pos())
    page.keyboard.press("Escape")
    goto(4)
    check("Ctrl+G goes to a line", pos().startswith("Ln 4"), pos())
    page.keyboard.press("Control+Tab"); page.wait_for_selector(".tab.active:has-text('README.md')")
    check("Ctrl+Tab switches to the next tab", True)
    page.keyboard.press("Control+Shift+Tab"); page.wait_for_selector(".tab.active:has-text('app.py')")
    page.keyboard.press("Control+Shift+P"); page.keyboard.type("Find in File"); page.keyboard.press("Enter"); page.wait_for_selector(".find-widget.visible")
    check("find opens the Monaco find widget", True)
    page.keyboard.press("Escape")
    page.keyboard.press("Control+Shift+P"); page.keyboard.type("Replace in File"); page.wait_for_selector(".palette-item.sel:has-text('Replace in File')"); page.keyboard.press("Enter"); page.wait_for_selector(".find-widget.visible.replaceToggled")
    check("replace opens the replace field", True)
    page.keyboard.press("Escape")
    page.click("[data-item=eol]"); page.wait_for_timeout(200)
    check("clicking EOL switches to CRLF", page.inner_text("[data-item=eol]") == "CRLF")
    page.click("[data-item=eol]")
    page.keyboard.press("Control+s"); page.wait_for_selector(".tab.dirty", state="detached", timeout=5000)
    check("Ctrl+S saves and clears the dirty dot", "# edit" in app_py.read_text())
    page.click(".egroup.focused .view-lines"); goto(1); page.keyboard.type("UNSAVED")
    page.wait_for_selector(".tab.dirty"); page.keyboard.press("Control+w"); page.wait_for_selector("[data-testid=unsaved-dialog]")
    check("closing a dirty tab asks Save / Don't Save / Cancel", all(page.locator(f"[data-testid=unsaved-{k}]").count() == 1 for k in ("save", "discard", "cancel")))
    page.click("[data-testid=unsaved-cancel]")
    check("Cancel keeps the tab open and dirty", page.locator(".tab.dirty").count() == 1)
    page.click(".tab.dirty .x"); page.wait_for_selector("[data-testid=unsaved-dialog]")
    page.click("[data-testid=unsaved-discard]"); page.wait_for_selector(".tab:has-text('app.py')", state="detached")
    check("Don't Save closes the tab and leaves the file alone", "UNSAVED" not in app_py.read_text() and page.locator(".tab").count() == 1)
    page.dblclick(node("src/app.py")); page.wait_for_selector(".tab:has-text('app.py')")
    page.click(".egroup.focused [data-action=split-right]"); page.wait_for_selector(".egroup >> nth=1")
    check("split right makes a second group beside the first", page.locator(".egroup").count() == 2 and page.locator(".egroups.gr-row").count() == 1)
    b0, b1 = page.locator(".egroup >> nth=0").bounding_box(), page.locator(".egroup >> nth=1").bounding_box()
    check("the groups sit side by side", b1["x"] > b0["x"] + 100 and abs(b1["y"] - b0["y"]) < 2, (b0, b1))
    check("both groups show the file", page.locator(".tab:has-text('app.py')").count() == 2)
    page.click(".egroup >> nth=1 >> .view-lines"); goto(1); page.keyboard.type("SHARED")
    page.wait_for_function("() => document.querySelectorAll('.tab.dirty').length === 2")
    page.wait_for_timeout(300)
    check("edits and dirty state are shared between groups", "SHARED" in page.locator(".egroup >> nth=0 >> .view-lines").inner_text())
    page.keyboard.press("Control+s"); page.wait_for_selector(".tab.dirty", state="detached", timeout=5000)
    page.click(".egroup >> nth=1 >> [data-action=split-down]"); page.wait_for_selector(".egroup >> nth=2")
    c0, c1, c2 = (page.locator(f".egroup >> nth={i}").bounding_box() for i in range(3))
    check("split down stacks the groups", page.locator(".egroups.gr-col").count() == 1 and c1["y"] > c0["y"] + 100 and c2["y"] > c1["y"] + 100, (c0, c1, c2))
    page.keyboard.press("Control+1"); check("Ctrl+1 focuses the first group", page.get_attribute(".egroup >> nth=0", "class").find("focused") >= 0)
    for _ in range(8):
        if page.locator(".egroup").count() == 1: break
        page.keyboard.press("Control+w"); page.wait_for_timeout(250)
    check("closing the last tab of a group removes the group", page.locator(".egroup").count() == 1)
    app_py.write_text(app_py.read_text().replace("SHARED", "", 1))
    for _ in range(8):
        if page.locator(".tab").count() == 0: break
        page.keyboard.press("Control+w"); page.wait_for_timeout(250)
    page.dblclick(node("src/app.py")); page.wait_for_selector(".tab:has-text('app.py')")
    page.dblclick(node("README.md")); page.wait_for_selector(".tab:has-text('README.md')")
    page.drag_and_drop(".tab:has-text('README.md')", ".tab:has-text('app.py')", target_position={"x": 3, "y": 10})
    page.wait_for_function("() => document.querySelector('.tab').textContent.includes('README.md')")
    check("dragging a tab reorders it", page.locator(".tab >> nth=0").inner_text().startswith("README.md"))
    page.click(".tab:has-text('README.md')", button="right"); page.wait_for_selector(".ctx-menu")
    labels = page.locator(".ctx-item").all_inner_texts()
    check("tab context menu has the file and split actions", all(any(w in l for l in labels) for w in ("Close Others", "Close to the Right", "Close Saved", "Copy Path", "Copy Relative Path", "Reveal in Explorer", "Split Right", "Split Down")), labels)
    page.keyboard.press("Escape")
    page.click(".tab:has-text('README.md')", button="middle"); page.wait_for_selector(".tab:has-text('README.md')", state="detached")
    check("middle click closes a tab", page.locator(".tab").count() == 1)
    ghost = pathlib.Path(sys.argv[3]) / "src" / "ghost.py"; ghost.write_text("x = 1\n")
    page.wait_for_selector(node("src/ghost.py"), timeout=8000); page.dblclick(node("src/ghost.py"))
    page.wait_for_selector(".tab:has-text('ghost.py')")
    page.click(".tab:has-text('app.py')"); page.click(".egroup.focused [data-action=split-right]"); page.wait_for_selector(".egroup >> nth=1")
    before = [page.locator(".egroup").count(), page.locator(".tab").all_inner_texts()]
    page.wait_for_timeout(300); ghost.unlink()
    page.reload(); page.wait_for_selector("body[data-editor=ready]", timeout=20000); page.wait_for_selector(".tab:has-text('app.py')")
    after = [page.locator(".egroup").count(), page.locator(".tab").all_inner_texts()]
    check("open tabs and groups are restored after reload", after[0] == 2 and after[1] == [t for t in before[1] if "ghost" not in t], (before, after))
    check("files deleted meanwhile are not restored", page.locator(".tab:has-text('ghost.py')").count() == 0)
    page.screenshot(path=images + "/ide-editor-groups.png")
    for _ in range(6):
        if page.locator(".tab").count() == 0: break
        page.keyboard.press("Control+w"); page.wait_for_timeout(120)
    # ---- problems and source control ----
    def open_quick(name):
        page.keyboard.press("Control+P"); page.wait_for_selector(".qp-input"); page.keyboard.type(name); page.wait_for_timeout(400); page.keyboard.press("Enter")
        page.wait_for_selector(f".tab:has-text('{name}')", timeout=10000)
    for name in ("broken.py", "bad.js", "bad.json"): open_quick(name)
    page.click("[data-item=problems]"); page.wait_for_selector("#panel-problems:not(.hidden)")
    try: page.wait_for_function("() => document.querySelectorAll('.pb-file').length >= 3", timeout=30000)
    except Exception: pass
    pfiles = page.locator(".pb-file .pb-name").all_inner_texts()
    check("Problems panel lists python, JS and JSON errors", {"broken.py", "bad.js", "bad.json"} <= set(pfiles), pfiles)
    check("status bar shows the error count", re.match(r"^\s*[1-9]", page.inner_text("[data-item=problems]")) is not None, page.inner_text("[data-item=problems]"))
    page.screenshot(path=images + "/ide-problems.png")
    page.click(".pb-row[data-path='src/broken.py']"); page.wait_for_selector(".tab.active:has-text('broken.py')")
    page.wait_for_function("() => /Ln 1,/.test(document.querySelector('[data-item=pos]').textContent)", timeout=5000)
    check("clicking a problem opens the file at its line", True)
    for _ in range(3): page.keyboard.press("Control+w"); page.wait_for_timeout(200)
    page.click(".ptab:text-is('Terminal')")
    sh = lambda *a: subprocess.run(["git", *a], cwd=sys.argv[3], capture_output=True, text=True).stdout.strip()
    check("branch shows in the status bar", "main" in page.inner_text("[data-item=branch]"), page.inner_text("[data-item=branch]"))
    readme = pathlib.Path(sys.argv[3]) / "README.md"; original = readme.read_text()
    page.click(".ab-item[data-view=scm]"); page.wait_for_selector(".scm-commitbox")
    readme.write_text(original + "\nchanged\n")
    page.wait_for_selector(".scm-row[data-path='README.md'][data-status=M]", timeout=10000)
    check("modified file listed under Changes", page.locator(".scm-group[data-group=changes]").count() == 1)
    page.click(".scm-row[data-path='README.md']"); page.wait_for_selector("[data-testid=git-diff] .monaco-diff-editor", timeout=10000)
    check("diff editor opens against HEAD", "changed" in page.locator("[data-testid=git-diff] .monaco-diff-editor").inner_text())
    page.screenshot(path=images + "/ide-scm.png")
    page.hover(".scm-row[data-path='README.md']"); page.click(".scm-row[data-path='README.md'] [title='Discard Changes']")
    page.wait_for_selector(".dialog >> text=Discard changes in README.md?")
    page.click(".dialog >> text=Cancel"); page.wait_for_timeout(300)
    check("cancelling the discard dialog keeps the changes", "changed" in readme.read_text())
    page.hover(".scm-row[data-path='README.md']"); page.click(".scm-row[data-path='README.md'] [title='Discard Changes']"); page.click(".dialog button:text-is('Discard Changes')")
    page.wait_for_selector(".scm-row[data-path='README.md']", state="detached", timeout=10000)
    check("discard restores the file", readme.read_text() == original)
    readme.write_text(original + "\nagain\n")
    page.wait_for_selector(".scm-row[data-path='README.md']", timeout=10000)
    page.hover(".scm-row[data-path='README.md']"); page.click(".scm-row[data-path='README.md'] [title='Stage Changes']"); page.wait_for_selector(".scm-group[data-group=staged]", timeout=10000)
    check("stage moves the file to Staged Changes", page.locator(".scm-row.staged[data-path='README.md']").count() == 1)
    check("commit is disabled without a message", page.locator(".scm-commit").is_disabled())
    page.fill(".scm-msg", "ui check commit $(touch pwned); `x`"); page.focus(".scm-msg"); page.keyboard.press("Control+Enter")
    page.wait_for_selector(".scm-group[data-group=staged]", state="detached", timeout=10000)
    check("Ctrl+Enter commits the staged files", sh("log", "-1", "--format=%s") == "ui check commit $(touch pwned); `x`" and not (pathlib.Path(sys.argv[3]) / "pwned").exists(), sh("log", "-1", "--format=%s"))
    check("the committed file is clean afterwards", sh("status", "--porcelain", "--", "README.md") == "", sh("status", "--porcelain"))
    page.click(".ab-item[data-view=explorer]")
    # Unscripted stage selection in production, fixed tool responses in this offline demo.
    page.click(".ab-item[data-view=factory]")
    page.fill("#idea", "build a demo")
    page.select_option("#view select[aria-label=Mode]", "interactive")
    check("goal view offers modes without stages", not page.locator("#factory-stack").count())
    page.click("#factory-start")
    page.click("[data-testid=permission-card] .perm-always", timeout=10000)
    page.wait_for_selector("#view h3:has-text('unverified')", timeout=15000)
    page.click("#view details summary")
    check("specialist trace and call count", "coder" in page.inner_text("#view") and "8 calls" in page.inner_text("#view"))
    check("no fabricated test pass", "No tests were run" in page.inner_text("#view"))
    page.screenshot(path=images + "/ide-factory.png")
    # settings editor
    page.click(".ab-item[data-view=settings]"); page.wait_for_selector("text=Default Model")
    check("settings groups are listed", all(page.locator(f"#view .sg:text-is('{g}')").count() == 1 for g in ("Editor", "Workbench", "Agent", "Security")))
    n_all = page.locator("#view .si").count()
    page.fill("#settings-search", "max steps"); page.wait_for_timeout(200)
    n_f = page.locator("#view .si").count()
    check("settings search filters the list", 0 < n_f < n_all and page.locator("#view .si[data-key='max_steps']").count() == 1, (n_f, n_all))
    check("search highlights matches", page.locator("#view .si mark").count() >= 1)
    page.fill("#settings-search", "zzzqqq"); check("search with no match says so", page.locator("#settings-none").count() == 1)
    page.fill("#settings-search", "")
    page.wait_for_selector("#view .si[data-key='api_base']")
    page.click(".scope-tab[data-scope=workspace]")
    check("workspace scope disables global-only settings", page.locator("#view .si[data-key='model'] input").first.is_disabled() and page.locator("#view .si[data-key='api_key'] input").first.is_disabled())
    check("workspace scope keeps workspace settings editable", page.locator("#view .si[data-key='max_steps'] input").first.is_enabled())
    page.click(".scope-tab[data-scope=global]")
    check("user scope enables them", page.locator("#view .si[data-key='model'] input").first.is_enabled())
    key_ph = page.get_attribute("#api-key", "placeholder")
    check("API key input is write-only (password type, no value)", page.get_attribute("#api-key", "type") == "password" and page.input_value("#api-key") == "" and "sk-" not in key_ph, key_ph)
    page.wait_for_timeout(800)
    page.evaluate("document.querySelectorAll('#view, #view *').forEach(e => { e.scrollTop = 0 })"); page.wait_for_timeout(200)
    page.screenshot(path=images + "/ide-settings.png")
    dev = "#view .si[data-key='api_base'] input"
    page.fill(dev, "http://localhost:9988/ui-check-model"); page.keyboard.press("Tab"); page.wait_for_timeout(800)
    check("chat endpoint saved", page.input_value(dev) == "http://localhost:9988/ui-check-model", page.input_value(dev))
    check("modified setting shows the reset control", page.locator("#view .si[data-key='api_base'] .si-gear").count() == 1)
    page.fill(dev, ""); page.keyboard.press("Tab"); page.wait_for_timeout(800)
    page.click(".ab-item[data-view=scm]"); page.click(".ab-item[data-view=settings]"); page.wait_for_selector("text=Default Model")
    check("clearing an endpoint persists", page.input_value(dev) == "", page.input_value(dev))
    rounds = "#view .si[data-key='max_steps'] input"
    page.fill(rounds, "999"); page.keyboard.press("Tab"); page.wait_for_timeout(300)
    check("out-of-range value shows an inline error", page.locator("#view .si[data-key='max_steps'] .si-error").count() == 1)
    page.fill(rounds, "7"); page.keyboard.press("Tab"); page.wait_for_timeout(800)
    page.click("#view .si[data-key='max_steps'] .si-gear"); page.wait_for_timeout(800)
    check("Reset Setting restores the default", page.input_value(rounds) == "25", page.input_value(rounds))
    page.click("#settings-json-btn"); page.wait_for_selector(".jf-text")
    jtxt = page.inner_text("#view")
    check("JSON view shows files with no secret values", "ui-check-model" not in jtxt and "sk-" not in jtxt and page.locator(".jf-text").count() >= 2)
    page.click("#settings-json-btn"); page.wait_for_selector("#settings-search")
    page.select_option("#view .si[data-key='workbench.colorTheme'] select", "light"); page.wait_for_timeout(400)
    check("theme switch in settings applies Light Modern", page.evaluate("document.documentElement.dataset.theme") == "light")
    page.select_option("#view .si[data-key='workbench.colorTheme'] select", "dark"); page.wait_for_timeout(400)
    check("theme switches back to Dark Modern", page.evaluate("document.documentElement.dataset.theme") == "dark")
    page.fill("#view .si[data-key='editor.fontSize'] input", "16"); page.keyboard.press("Tab"); page.wait_for_timeout(300)
    check("editor font size preference is stored", page.evaluate("JSON.parse(localStorage.getItem('agentide:user-prefs'))['editor.fontSize']") == 16)
    page.click("#view .si[data-key='editor.fontSize'] .si-gear"); page.wait_for_timeout(300)
    check("security section is read-only", page.locator("#view .si[data-key^='security.'] input, #view .si[data-key^='security.'] select").count() == 0 and page.locator("#view .si[data-key^='security.']").count() >= 4)
    page.click(".ab-item[data-view=scm]"); page.click("text=Show agent activity"); page.wait_for_selector("table.t")
    check("activity table has roles", "coder" in page.locator("#view").inner_text())
    bad = [t for k, t in console if re.search(r"Content.Security.Policy|Refused to", t) or k == "pageerror"]
    check("no CSP violations or page errors", not bad, bad[:3])
    check("only 127.0.0.1 requests", hosts <= {"127.0.0.1"}, sorted(hosts))
    b.close()
sys.exit(0 if all(ok for _, ok in results) else 1)
'''


def main() -> int:
    """Start the stub IDE, run the browser checks, print the result."""
    py = ensure_playwright()
    if py is None:
        print("NO BROWSER: could not install or launch Chromium via Playwright.")
        print(f"Unverified in a browser: {UNVERIFIED}.")
        return 0
    IMAGES.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp()).resolve()
    ws = tmp / "ws"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "app.py").write_text('def add(a, b):\n    """Add two numbers."""\n    return a + b\n\n\nprint(add(1, 2))\n')
    (ws / "README.md").write_text("# Demo\n\nHello **world**.\n")
    (ws / "src" / "broken.py").write_text("def broken(:\n    pass\n")
    (ws / "src" / "bad.js").write_text("const = ;\n")
    (ws / "src" / "bad.json").write_text('{"a": }\n')
    env = {k: v for k, v in os.environ.items() if "KEY" not in k and "TOKEN" not in k}
    env.update({"AGENT_CONFIG_DIR": str(tmp / "cfg"), "SHELL": "/bin/sh", "PYTHONUNBUFFERED": "1",
                "GIT_AUTHOR_NAME": "UI Check", "GIT_AUTHOR_EMAIL": "ui@example.com", "GIT_COMMITTER_NAME": "UI Check", "GIT_COMMITTER_EMAIL": "ui@example.com"})
    for cmd in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "-m", "initial"]):
        subprocess.run(["git", *cmd], cwd=ws, env=env, check=True, capture_output=True)
    server = subprocess.Popen([sys.executable, "-m", "agent", "ide", "--stub", "--no-browser", "--port", "0",
                               "--workspace", str(ws)], cwd=ROOT, env=env, stdout=subprocess.PIPE, text=True)
    try:
        url = None
        deadline = time.time() + 20
        assert server.stdout is not None
        while time.time() < deadline and url is None:
            line = server.stdout.readline()
            m = re.search(r"Ciro IDE: (http://127\.0\.0\.1:\d+/\?t=\S+)", line)
            url = m.group(1) if m else None
        if url is None:
            print("FAIL: the server did not print its URL")
            return 1
        return subprocess.run([py, "-c", CHILD, url, str(IMAGES), str(ws)], check=False).returncode
    finally:
        server.terminate()
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    sys.exit(main())
