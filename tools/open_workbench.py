"""Start the local workbench and open the requested view in a browser.

This is the cross-platform half of the one-click launchers. It uses only the
standard library so it can run before the research package is imported.
"""

from __future__ import annotations

import argparse
import http.client
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
VIEWS = ("factors", "discovery", "pipeline", "improvements", "workflows", "launch")


def find_port(preferred: int) -> int:
    """Return the first free port starting at the preferred one."""
    for port in range(preferred, min(preferred + 20, 65536)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as candidate:
            candidate.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                candidate.bind((HOST, port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"No free port between {preferred} and {preferred + 19}.")


def view_url(port: int, view: str) -> str:
    return f"http://{HOST}:{port}/?view={view}"


def _responding(port: int) -> bool:
    connection = http.client.HTTPConnection(HOST, port, timeout=0.5)
    try:
        connection.request("GET", "/")
        response = connection.getresponse()
        response.read()
        return response.status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def _wait_for_server(process: subprocess.Popen, port: int, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = process.poll()
        if status is not None:
            raise RuntimeError(f"The workbench server exited with code {status}.")
        if _responding(port):
            return
        time.sleep(0.2)
    raise RuntimeError(
        "The workbench server did not become ready. "
        "Check the messages above, then run `uv run research serve` directly."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--view", choices=VIEWS, default="factors")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not (ROOT / "web/dist/index.html").is_file():
        print(
            "web/dist/index.html is missing. Rebuild the web workbench first: "
            "npm --prefix web ci && npm --prefix web run build",
            file=sys.stderr,
        )
        return 1
    try:
        port = find_port(args.port)
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1

    def stop_on_signal(signum, frame):  # noqa: ARG001
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_on_signal)
    process = subprocess.Popen(
        [sys.executable, "-m", "research_layer", "serve", "--host", HOST, "--port", str(port)],
        cwd=ROOT,
    )
    try:
        _wait_for_server(process, port)
        address = view_url(port, args.view)
        print(f"Research workbench: {address}", flush=True)
        print("Keep this window open. Press Ctrl+C to stop.", flush=True)
        if not args.no_browser and not webbrowser.open(address, new=2):
            print("Could not open a browser automatically; open the address above.", flush=True)
        return process.wait()
    except KeyboardInterrupt:
        print("\nStopping research workbench...")
        return 0
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
