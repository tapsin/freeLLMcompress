#!/usr/bin/env python3
"""
freeLLMcompress - OpenAI-compatible API Share TUI
=================================================

Turns the local chat environment into an OpenAI-compatible HTTP endpoint and
lets you choose the port, bind address and API key from a small terminal UI.

The heavy lifting is done by gateway/sse_gateway.py, which already speaks
/v1/chat/completions, /v1/completions, /v1/models and the Anthropic
/v1/messages dialect. This tool only supervises that gateway:

    engine (llama-server)  ->  sse_gateway.py  ->  http://HOST:PORT/v1

Usage
-----
    python3 scripts/api_share_tui.py                 # interactive TUI
    python3 scripts/api_share_tui.py --print         # print client config
    python3 scripts/api_share_tui.py --start         # start in background
    python3 scripts/api_share_tui.py --stop          # stop background share
    python3 scripts/api_share_tui.py --status        # one-shot status

Config is stored in workspace/run/api_share.json and survives restarts.
Only the Python standard library is required. On Windows, install
`windows-curses` for the full-screen UI; otherwise a plain menu is used.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FROZEN = bool(getattr(sys, "frozen", False))
_BUNDLE = Path(getattr(sys, "_MEIPASS", REPO_ROOT)) if FROZEN else REPO_ROOT
_LAUNCH_DIR = Path(sys.executable).resolve().parent if FROZEN else REPO_ROOT
WORKSPACE = Path(os.environ.get("WORKSPACE_DIR") or (_LAUNCH_DIR / "workspace"))
RUN_DIR = WORKSPACE / "run"
LOG_DIR = WORKSPACE / "logs"
CONFIG_PATH = RUN_DIR / "api_share.json"
PID_PATH = RUN_DIR / "api_share.pid"
LOG_PATH = LOG_DIR / "api_share.log"
CLIENT_PATH = RUN_DIR / "api_share_client.json"
GATEWAY_SCRIPT = (_BUNDLE / "gateway" / "sse_gateway.py") if FROZEN else (REPO_ROOT / "gateway" / "sse_gateway.py")

DEFAULT_PORT = 8790
DEFAULT_HOST = "127.0.0.1"
DEFAULT_UPSTREAM = os.environ.get("LLAMA_BACKEND_URL", "http://127.0.0.1:8789")

BANNER = "freeLLMcompress - API Share"


# ---------------------------------------------------------------------------
# config / helpers
# ---------------------------------------------------------------------------

def ensure_dirs() -> None:
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)


def new_key() -> str:
    return "sk-free-" + secrets.token_hex(16)


def load_config() -> dict:
    ensure_dirs()
    cfg = {
        "host": DEFAULT_HOST,
        "port": DEFAULT_PORT,
        "api_key": "",
        "upstream": DEFAULT_UPSTREAM,
        "model": "auto",
    }
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    if not cfg.get("api_key"):
        cfg["api_key"] = new_key()
    return cfg


def save_config(cfg: dict) -> None:
    ensure_dirs()
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass


def port_open(host: str, port: int, timeout: float = 0.35) -> bool:
    probe = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    try:
        with socket.create_connection((probe, port), timeout=timeout):
            return True
    except OSError:
        return False


def port_free(port: int) -> bool:
    return not port_open("127.0.0.1", port, timeout=0.2)


def read_pid() -> int | None:
    try:
        return int(PID_PATH.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True, text=True, check=False,
        ).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def share_running(cfg: dict) -> bool:
    pid = read_pid()
    if pid_alive(pid) and port_open(cfg["host"], int(cfg["port"])):
        return True
    # A gateway may have been started by ./modchip start on the same port.
    return port_open(cfg["host"], int(cfg["port"]))


def api_models(cfg: dict) -> list:
    probe = "127.0.0.1" if cfg["host"] in ("0.0.0.0", "::") else cfg["host"]
    url = f"http://{probe}:{cfg['port']}/v1/models"
    req = urllib.request.Request(url)
    if cfg.get("api_key"):
        req.add_header("Authorization", "Bearer " + cfg["api_key"])
    try:
        with urllib.request.urlopen(req, timeout=2) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        return [m.get("id", "?") for m in data.get("data", [])]
    except (urllib.error.URLError, OSError, ValueError):
        return []


def client_config(cfg: dict) -> dict:
    host = cfg["host"]
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    models = api_models(cfg) if share_running(cfg) else []
    return {
        "base_url": f"http://{shown}:{cfg['port']}/v1",
        "api_key": cfg["api_key"],
        "model": models[0] if models else cfg.get("model", "auto"),
        "note": "OpenAI-compatible. Use any OpenAI SDK with this base_url and api_key.",
    }


def write_client_config(cfg: dict) -> dict:
    data = client_config(cfg)
    ensure_dirs()
    CLIENT_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(CLIENT_PATH, 0o600)
    except OSError:
        pass
    return data


def start_share(cfg: dict) -> tuple[bool, str]:
    if share_running(cfg):
        return True, f"already listening on {cfg['host']}:{cfg['port']}"
    if not port_free(int(cfg["port"])):
        return False, f"port {cfg['port']} is already in use"
    if not GATEWAY_SCRIPT.exists():
        return False, f"gateway not found: {GATEWAY_SCRIPT}"
    if not cfg.get("api_key"):
        cfg["api_key"] = new_key()
        save_config(cfg)

    env = os.environ.copy()
    env["GATEWAY_HOST"] = cfg["host"]
    env["GATEWAY_PORT"] = str(cfg["port"])
    env["GATEWAY_API_KEY"] = cfg["api_key"]
    env["LLAMA_BACKEND_URL"] = cfg.get("upstream") or DEFAULT_UPSTREAM

    ensure_dirs()
    log = open(LOG_PATH, "ab")
    kwargs = {"stdout": log, "stderr": log, "stdin": subprocess.DEVNULL, "env": env}
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
        )
    else:
        kwargs["start_new_session"] = True

    proc = subprocess.Popen(
        [sys.executable, str(GATEWAY_SCRIPT), str(cfg["port"])], **kwargs
    )
    PID_PATH.write_text(str(proc.pid), encoding="utf-8")

    for _ in range(40):
        if port_open(cfg["host"], int(cfg["port"])):
            return True, f"listening on {cfg['host']}:{cfg['port']}"
        if proc.poll() is not None:
            break
        time.sleep(0.15)
    return False, f"gateway did not start (see {LOG_PATH})"


def stop_share(cfg: dict) -> tuple[bool, str]:
    pid = read_pid()
    if not pid_alive(pid):
        try:
            PID_PATH.unlink()
        except OSError:
            pass
        return True, "not running"
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, check=False)
        else:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
    except OSError:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    for _ in range(30):
        if not pid_alive(pid):
            break
        time.sleep(0.1)
    try:
        PID_PATH.unlink()
    except OSError:
        pass
    return True, "stopped"


def status_line(cfg: dict) -> str:
    running = share_running(cfg)
    if not running:
        return "STOPPED"
    models = api_models(cfg)
    if models:
        return "LIVE  " + ", ".join(models[:2])
    return "LISTENING (engine not ready)"


def print_config(cfg: dict) -> None:
    data = write_client_config(cfg)
    print(json.dumps(data, indent=2))


# ---------------------------------------------------------------------------
# curses UI
# ---------------------------------------------------------------------------

def _draw(stdscr, cfg: dict, message: str) -> None:
    import curses

    stdscr.erase()
    h, w = stdscr.getmaxyx()
    title = f" {BANNER} "
    stdscr.attron(curses.A_REVERSE)
    stdscr.addnstr(0, 0, title.ljust(w), w)
    stdscr.attroff(curses.A_REVERSE)

    running = share_running(cfg)
    state = "LIVE" if running else "STOPPED"
    color = 2 if running else 1
    try:
        stdscr.attron(curses.color_pair(color) | curses.A_BOLD)
        stdscr.addnstr(2, 2, f"Status    : {state}", w - 4)
        stdscr.attroff(curses.color_pair(color) | curses.A_BOLD)
    except curses.error:
        stdscr.addnstr(2, 2, f"Status    : {state}", w - 4)

    shown = "127.0.0.1" if cfg["host"] in ("0.0.0.0", "::") else cfg["host"]
    rows = [
        ("Bind      ", f"{cfg['host']}:{cfg['port']}" + ("   (LAN / share)" if cfg["host"] == "0.0.0.0" else "   (this computer only)")),
        ("OpenAI URL", f"http://{shown}:{cfg['port']}/v1"),
        ("API key   ", cfg["api_key"]),
        ("Upstream  ", cfg.get("upstream", DEFAULT_UPSTREAM)),
        ("Models    ", ", ".join(api_models(cfg)) if running else "-"),
    ]
    y = 4
    for label, value in rows:
        stdscr.addnstr(y, 2, label, w - 4)
        stdscr.addnstr(y, 14, str(value), max(0, w - 16))
        y += 1

    stdscr.addnstr(y + 1, 2, "S start/stop   P port   H bind address   K new key", w - 4)
    stdscr.addnstr(y + 2, 2, "C write client config   R refresh   Q quit", w - 4)
    stdscr.addnstr(y + 4, 2, message, w - 4)
    stdscr.addnstr(h - 2, 2, "Point any OpenAI SDK at the URL above. Keep the key private.", w - 4)
    stdscr.refresh()


def _prompt(stdscr, label: str) -> str:
    import curses

    h, w = stdscr.getmaxyx()
    try:
        curses.curs_set(1)
    except curses.error:
        pass
    stdscr.timeout(-1)
    stdscr.addnstr(h - 3, 2, label, w - 4)
    stdscr.clrtoeol()
    stdscr.refresh()
    try:
        raw = stdscr.getstr(h - 3, min(2 + len(label), max(0, w - 2)), 40)
        return raw.decode("utf-8", "replace").strip()
    except curses.error:
        return ""
    finally:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        stdscr.timeout(1000)


def curses_ui(cfg: dict) -> None:
    import curses

    def run(stdscr):
        curses.curs_set(0)
        stdscr.timeout(1000)
        try:
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_RED, -1)
            curses.init_pair(2, curses.COLOR_GREEN, -1)
            curses.init_pair(3, curses.COLOR_YELLOW, -1)
        except curses.error:
            pass

        message = "Ready. Press S to start sharing."
        while True:
            _draw(stdscr, cfg, message)
            ch = stdscr.getch()
            if ch == -1:
                continue
            key = chr(ch).lower() if 0 <= ch < 256 else ""

            if key == "q":
                return
            if key == "s":
                if share_running(cfg):
                    ok, message = stop_share(cfg)
                else:
                    ok, message = start_share(cfg)
            elif key == "p":
                value = _prompt(stdscr, "Port: ")
                if value:
                    try:
                        port = int(value)
                        if 1024 <= port <= 65535:
                            if share_running(cfg):
                                stop_share(cfg)
                            cfg["port"] = port
                            save_config(cfg)
                            message = f"Port set to {port}."
                        else:
                            message = "Port must be 1024-65535."
                    except ValueError:
                        message = "Not a number."
            elif key == "h":
                was_running = share_running(cfg)
                if was_running:
                    stop_share(cfg)
                cfg["host"] = "0.0.0.0" if cfg["host"] == "127.0.0.1" else "127.0.0.1"
                save_config(cfg)
                message = ("LAN mode: anyone who can reach this port and has the key can use the API."
                           if cfg["host"] == "0.0.0.0" else "Local mode: only this computer.")
            elif key == "k":
                cfg["api_key"] = new_key()
                save_config(cfg)
                if share_running(cfg):
                    stop_share(cfg)
                    ok, message = start_share(cfg)
                    message = "New key generated; share restarted."
                else:
                    message = "New key generated."
            elif key == "c":
                data = write_client_config(cfg)
                message = f"Client config written to {CLIENT_PATH}"
                _ = data
            elif key == "r":
                message = "Refreshed."

    curses.wrapper(run)


# ---------------------------------------------------------------------------
# plain fallback
# ---------------------------------------------------------------------------

def plain_ui(cfg: dict) -> None:
    while True:
        print()
        print("=" * 66)
        print(f" {BANNER}")
        print("=" * 66)
        print(f" Status    : {status_line(cfg)}")
        shown = "127.0.0.1" if cfg["host"] in ("0.0.0.0", "::") else cfg["host"]
        print(f" Bind      : {cfg['host']}:{cfg['port']}")
        print(f" OpenAI URL: http://{shown}:{cfg['port']}/v1")
        print(f" API key   : {cfg['api_key']}")
        print(f" Upstream  : {cfg.get('upstream', DEFAULT_UPSTREAM)}")
        print("-" * 66)
        print(" [s] start/stop  [p] port  [h] bind  [k] new key")
        print(" [c] client config  [r] refresh  [q] quit")
        choice = input(" > ").strip().lower()
        if choice == "q":
            return
        if choice == "s":
            if share_running(cfg):
                print(" ", stop_share(cfg)[1])
            else:
                print(" ", start_share(cfg)[1])
        elif choice == "p":
            value = input(" Port: ").strip()
            try:
                port = int(value)
                if 1024 <= port <= 65535:
                    if share_running(cfg):
                        stop_share(cfg)
                    cfg["port"] = port
                    save_config(cfg)
                else:
                    print(" Port must be 1024-65535.")
            except ValueError:
                print(" Not a number.")
        elif choice == "h":
            if share_running(cfg):
                stop_share(cfg)
            cfg["host"] = "0.0.0.0" if cfg["host"] == "127.0.0.1" else "127.0.0.1"
            save_config(cfg)
            print(" LAN mode." if cfg["host"] == "0.0.0.0" else " Local mode.")
        elif choice == "k":
            cfg["api_key"] = new_key()
            save_config(cfg)
            print(" New key generated.")
        elif choice == "c":
            print_config(cfg)
        elif choice == "r":
            continue


def main() -> int:
    parser = argparse.ArgumentParser(description="Share freeLLMcompress as an OpenAI-compatible API")
    parser.add_argument("--port", type=int, help="port to listen on (default 8790)")
    parser.add_argument("--host", help="bind address (127.0.0.1 or 0.0.0.0)")
    parser.add_argument("--key", help="API key clients must send")
    parser.add_argument("--upstream", help="engine base URL (default http://127.0.0.1:8789)")
    parser.add_argument("--start", action="store_true", help="start the share and exit")
    parser.add_argument("--stop", action="store_true", help="stop the share and exit")
    parser.add_argument("--status", action="store_true", help="print status and exit")
    parser.add_argument("--print", dest="print_config_only", action="store_true",
                        help="print the OpenAI client config and exit")
    parser.add_argument("--plain", action="store_true", help="force the plain menu")
    args = parser.parse_args()

    cfg = load_config()
    if args.port:
        cfg["port"] = args.port
    if args.host:
        cfg["host"] = args.host
    if args.key:
        cfg["api_key"] = args.key
    if args.upstream:
        cfg["upstream"] = args.upstream
    save_config(cfg)

    if args.status:
        print(status_line(cfg))
        return 0
    if args.print_config_only:
        print_config(cfg)
        return 0
    if args.start:
        ok, msg = start_share(cfg)
        print(("OK: " if ok else "ERROR: ") + msg)
        if ok:
            print_config(cfg)
        return 0 if ok else 1
    if args.stop:
        ok, msg = stop_share(cfg)
        print(msg)
        return 0

    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if args.plain or not interactive or not shutil.which("tput") and os.name != "nt":
        plain_ui(cfg)
        return 0
    try:
        curses_ui(cfg)
    except ImportError:
        print("curses is not available; using the plain menu.")
        plain_ui(cfg)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
