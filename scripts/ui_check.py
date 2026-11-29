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
IMAGES = ROOT / "docs" / "images"
VENV = Path("/tmp/ui-venv")
UNVERIFIED = ("editor interactions, terminal rendering, theme toggle, shortcuts, diff hunk buttons, "
              "graph rendering")


def ensure_playwright() -> str | None:
    """Return a python executable that can import playwright and launch chromium, else None."""
    py = VENV / "bin" / "python"
    try:
        if not py.exists():
            subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True, capture_output=True)
        if subprocess.run([str(py), "-c", "import playwright"], capture_output=True).returncode != 0:
            subprocess.run([str(py), "-m", "pip", "install", "-q", "playwright"], check=True, capture_output=True)
        probe = ("from playwright.sync_api import sync_playwright\n"
                 "with sync_playwright() as p:\n    p.chromium.launch().close()\n")
        if subprocess.run([str(py), "-c", probe], capture_output=True).returncode != 0:
            subprocess.run([str(VENV / "bin" / "playwright"), "install", "chromium"], check=True, capture_output=True)
            if subprocess.run([str(py), "-c", probe], capture_output=True).returncode != 0:
                return None
        return str(py)
    except (subprocess.CalledProcessError, OSError):
        return None


CHILD = r'''
import json, pathlib, re, sys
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
    page.click(".ab-item[data-view=search]"); page.wait_for_selector("text=Workspace search is not available")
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
    # terminal
    page.keyboard.press("Control+`"); page.click("text=Allow once", timeout=10000)  # shell permission is "ask"
    page.wait_for_selector(".xterm-screen", timeout=15000)
    page.wait_for_timeout(1500); page.click(".xterm-screen"); page.keyboard.type("echo UI_$((20+22))\n"); page.wait_for_timeout(1500)
    rows = page.locator(".xterm-rows").inner_text()
    check("terminal renders shell output", "UI_42" in rows, rows[-60:].replace("\n", " "))
    page.click("#bottom-close")
    # chat with permission dialogs and a reviewable diff
    page.fill("#chat-input", "create notes"); page.click("text=Send")
    for _ in range(4):
        try: page.click("text=Allow once", timeout=5000)
        except Exception: break
    page.wait_for_selector("text=Finished", timeout=20000)
    check("chat streamed tool calls and answer", page.locator(".msg.tool").count() >= 3 and "notes.txt" in page.locator("#chat-log").inner_text())
    page.screenshot(path=images + "/ide-chat.png")
    page.keyboard.press("Control+`"); page.click(".ptab[data-panel=changes]"); page.wait_for_selector("#panel-changes .list-item")
    page.click("#panel-changes .list-item >> nth=0"); page.wait_for_selector(".hunk")
    check("diff view lists hunks with accept/reject", page.locator(".hunk button:has-text('Reject')").count() >= 1)
    page.click(".hunk button:has-text('Reject') >> nth=0"); page.wait_for_timeout(1200)
    check("hunk reject updates the state", page.locator(".hunk .pill:has-text('rejected')").count() == 1)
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
    # factory
    page.click(".ab-item[data-view=factory]"); page.fill("#idea", "a text statistics tool"); page.click("#factory-start")
    page.wait_for_selector("[data-testid=checkpoint]", timeout=30000)
    check("checkpoint card shown", True)
    for _ in range(2):
        page.click("[data-testid=checkpoint] >> text=Approve"); page.wait_for_timeout(500)
        try: page.wait_for_selector("[data-testid=checkpoint]", timeout=20000)
        except Exception: break
    page.wait_for_function("document.querySelector('[data-testid=run-state]') && /passed/.test(document.querySelector('[data-testid=run-state]').textContent)", timeout=60000)
    page.wait_for_function("document.querySelectorAll('[data-testid=pipeline-graph] rect.s-done').length >= 10", timeout=20000)
    nodes = page.locator("[data-testid=pipeline-graph] .gnode").count()
    check("pipeline graph rendered with nodes", nodes >= 10, nodes)
    check("debug counter visible", "debug round" in page.locator("[data-testid=debug-counter]").inner_text())
    page.click("#bottom-close") if page.locator("#bottom:not(.collapsed)").count() else None
    page.screenshot(path=images + "/ide-factory.png")
    # settings
    page.click(".ab-item[data-view=settings]"); page.wait_for_selector("text=Per-role models")
    page.select_option("#scope", "workspace")
    check("workspace scope disables model and key", page.locator("input[placeholder^='paste an API key'], input[placeholder^='a key is stored']").first.is_disabled())
    page.select_option("#scope", "global")
    page.screenshot(path=images + "/ide-settings.png")
    dev = "#view tr:has(td:text-is('Developer')) input[type=text] >> nth=0"
    page.fill(dev, "openai/ui-check-model"); page.keyboard.press("Tab"); page.wait_for_timeout(800)
    check("per-role model saved", page.input_value(dev) == "openai/ui-check-model", page.input_value(dev))
    page.fill(dev, ""); page.keyboard.press("Tab"); page.wait_for_timeout(800)
    page.click(".ab-item[data-view=scm]"); page.click(".ab-item[data-view=settings]"); page.wait_for_selector("text=Per-role models")
    check("clearing a per-role field persists", page.input_value(dev) == "", page.input_value(dev))
    page.click(".ab-item[data-view=scm]"); page.click("text=Show agent activity"); page.wait_for_selector("table.t")
    check("activity table has roles", "Developer" in page.locator("#view").inner_text())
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
    env = {k: v for k, v in os.environ.items() if "KEY" not in k and "TOKEN" not in k}
    env.update({"AGENT_CONFIG_DIR": str(tmp / "cfg"), "SHELL": "/bin/sh", "PYTHONUNBUFFERED": "1"})
    server = subprocess.Popen([sys.executable, "-m", "agent", "ide", "--stub", "--no-browser", "--port", "0",
                               "--workspace", str(ws)], cwd=ROOT, env=env, stdout=subprocess.PIPE, text=True)
    try:
        url = None
        deadline = time.time() + 20
        while time.time() < deadline and url is None:
            line = server.stdout.readline()
            m = re.search(r"Agent IDE: (http://127\.0\.0\.1:\d+/\?t=\S+)", line)
            url = m.group(1) if m else None
        if url is None:
            print("FAIL: the server did not print its URL")
            return 1
        return subprocess.run([py, "-c", CHILD, url, str(IMAGES), str(ws)]).returncode
    finally:
        server.terminate()
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    sys.exit(main())
