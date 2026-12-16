import importlib.resources
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.ide_helpers import run, running

STATIC = Path(__file__).resolve().parent.parent / "agent" / "ide" / "static"
VENDOR = STATIC / "vendor"
JS_FILES = sorted((STATIC / "js").rglob("*.js"))
OWN = [STATIC / "index.html", *JS_FILES, *STATIC.glob("css/*.css")]


def test_vendor_files_exist():
    required = ["monaco/vs/loader.js", "monaco/vs/editor/editor.main.js", "monaco/vs/editor/editor.main.css",
                "monaco/vs/base/worker/workerMain.js", "monaco/vs/base/browser/ui/codicons/codicon/codicon.ttf",
                "xterm/xterm.js", "xterm/xterm.css", "xterm-addon-fit/addon-fit.js",
                "monaco/LICENSE", "xterm/LICENSE", "xterm-addon-fit/LICENSE", "VERSIONS.md"]
    for rel in required:
        assert (VENDOR / rel).is_file(), rel
    for lang, files in {"json": ("jsonMode.js", "jsonWorker.js"), "css": ("cssMode.js", "cssWorker.js"), "html": ("htmlMode.js", "htmlWorker.js"),
                        "typescript": ("tsMode.js", "tsWorker.js")}.items():
        for name in files:
            assert (VENDOR / "monaco/vs/language" / lang / name).is_file(), name
    assert len(list((VENDOR / "monaco/vs/basic-languages").rglob("*.js"))) >= 50
    assert sum(f.stat().st_size for f in VENDOR.rglob("*") if f.is_file()) < 15 * 1024 * 1024


def test_index_references_exist():
    html = (STATIC / "index.html").read_text()
    refs = re.findall(r'(?:src|href)="(/static/[^"]+)"', html)
    assert refs
    for ref in refs:
        assert (STATIC / ref[len("/static/"):]).is_file(), ref


def test_every_js_import_exists():
    for js in JS_FILES:
        for target in re.findall(r"from '(\.{1,2}/[\w./-]+\.js)'", js.read_text()):
            assert (js.parent / target).resolve().is_file(), (js.name, target)


def test_no_external_urls_in_own_files():
    for f in OWN:
        text = f.read_text()
        for url in re.findall(r"https?://[^\s'\"<>)]+", text):
            assert url == "http://www.w3.org/2000/svg", (f.name, url)


def test_no_inner_html_assignment_outside_markdown():
    for f in JS_FILES:
        if f.name != "markdown.js":
            assert not re.search(r"innerHTML\s*=|outerHTML\s*=|insertAdjacentHTML|document\.write", f.read_text()), f.name


def test_no_inline_scripts_or_handlers():
    html = (STATIC / "index.html").read_text()
    assert not re.search(r"<script(?![^>]*\bsrc=)", html)
    assert not re.search(r"\son\w+=", html)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_js_syntax_with_node():
    for f in JS_FILES:
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True, check=False)
        assert r.returncode == 0, (f.name, r.stderr)


def test_index_and_assets_served_with_csp(tmp_path):
    async def go():
        async with running(tmp_path) as (_server, s, base):
            for path, ctype in (("/", "text/html"), ("/static/js/main.js", "javascript"), ("/static/css/app.css", "text/css"), ("/static/css/tokens-dark.css", "text/css"),
                                ("/static/js/shell/layout.js", "javascript"),
                                ("/static/vendor/monaco/vs/loader.js", "javascript")):
                async with s.get(base + path) as r:
                    assert r.status == 200, path
                    assert ctype in r.headers["Content-Type"], (path, r.headers["Content-Type"])
                    csp = r.headers["Content-Security-Policy"]
                    assert "script-src 'self'" in csp and "unsafe-eval" not in csp
            async with s.get(base + "/static/../../pyproject.toml") as r:
                assert r.status in (400, 403, 404)
            async with s.get(base + "/static/%2e%2e/%2e%2e/pyproject.toml") as r:
                assert r.status in (400, 403, 404)
    run(go())


def test_packaging_includes_static():
    assert importlib.resources.files("agent.ide").joinpath("static", "index.html").is_file()
    text = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text()
    assert '"agent.ide"' in text and "static/vendor" in text and "aiohttp" in text


def test_colors_only_in_token_files():
    """Components use var(--vscode-*); hex and rgb colors live in the two tokens files."""
    for f in [*STATIC.glob("css/*.css"), *JS_FILES]:
        if f.name.startswith("tokens-"):
            continue
        text = f.read_text()
        assert not re.search(r"(?<![\w&])#[0-9a-fA-F]{3,8}\b", text), f.name
        assert "rgb(" not in text and "rgba(" not in text, f.name


def test_token_files_define_the_same_names():
    names = lambda p: set(re.findall(r"--vscode-[\w-]+", (STATIC / "css" / p).read_text()))
    assert names("tokens-dark.css") == names("tokens-light.css")
    assert len(names("tokens-dark.css")) > 60
