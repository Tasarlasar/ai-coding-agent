"""`python -m agent ide --workspace DIR`: start the local IDE server and open the browser."""
from __future__ import annotations

import argparse
import asyncio
import signal
import sys
import webbrowser

from agent.ide.app import IdeConfig, IdeServer


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent ide", description="Local web IDE (binds to 127.0.0.1 only)")
    p.add_argument("--workspace", help="workspace directory the IDE and agents may work in")
    p.add_argument("--port", type=int, default=0, help="port to listen on (default: a free port)")
    p.add_argument("--no-browser", action="store_true", help="print the URL but do not open a browser")
    p.add_argument("--stub", action="store_true", help="offline demo: scripted agents, no model or key")
    p.add_argument("--model", help="default model name")
    p.add_argument("--api-base", help="OpenAI-compatible endpoint, e.g. http://localhost:8000/v1")
    return p


async def _serve(server: IdeServer, port: int, open_browser: bool) -> None:
    await server.start(port)
    print(f"Agent IDE: {server.launch_url()}", flush=True)
    print("If the browser did not open, restart the IDE to get a new link. Press Ctrl-C to stop.", flush=True)
    if open_browser:
        webbrowser.open(server.launch_url())
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass
    try:
        await stop.wait()
    finally:
        await server.stop()


def main(argv: list[str]) -> int:
    """Entry point of the ide command. Returns the process exit code."""
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    if not 0 <= args.port <= 65535:
        print("--port must be between 0 and 65535")
        return 2
    from agent import cli as main_cli
    workspace = main_cli._choose_workspace(args.workspace)
    if workspace is None:
        return 1
    overrides = {k: v for k, v in (("model", args.model), ("api_base", args.api_base)) if v is not None}
    if args.stub and "model" not in overrides:
        overrides["model"] = "stub"
    server = IdeServer(IdeConfig(workspace=workspace, stub=args.stub, overrides=overrides))
    try:
        asyncio.run(_serve(server, args.port, not args.no_browser))
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        print(f"could not start the server: {exc.strerror or exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
