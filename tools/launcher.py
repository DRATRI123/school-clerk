"""One-click launcher for SCHOOL CLERK PRO on a single computer.

Started by START-SchoolClerk.bat (Windows) or start.sh (Linux/macOS) with the Python of
backend/.venv. On every start it:

1. installs or updates the backend's Python packages (only when pyproject.toml changed);
2. builds the web app once (needs Node.js) unless frontend/out already exists;
3. creates data/settings.env with fresh secret keys on the first run (kept afterwards);
4. backs up the database (last 10 copies in data/backups);
5. applies database migrations;
6. starts the server on http://127.0.0.1:<port>/ and opens the browser.

Everything stays on this computer: data/ holds the database, uploaded files, backups and
the secret keys. Back up the whole data/ folder.
Options: --port N, --no-browser, --rebuild (build the web app again), --no-pdf (skip the
PDF engine download), --lan (also listen on the local network; share with care).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import secrets
import shutil
import socket
import subprocess  # noqa: S404 - runs the project's own build and server tools
import sys
import time
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
WEB_OUT = FRONTEND / "out"
DATA = ROOT / "data"
ENV_FILE = DATA / "settings.env"
STAMP_DIR = BACKEND / ".venv"
PY = sys.executable
IS_WINDOWS = os.name == "nt"


def say(en: str, gu: str = "") -> None:
    print(f"  {en}" + (f"\n  {gu}" if gu else ""), flush=True)


def fail(en: str, gu: str = "") -> None:
    print()
    say("ERROR: " + en, ("ભૂલ: " + gu) if gu else "")
    print()
    sys.exit(1)


def run(cmd: list[str], cwd: Path, what: str, env: dict | None = None) -> None:
    result = subprocess.run(cmd, cwd=cwd, env=env)  # noqa: S603 - fixed commands, no shell
    if result.returncode != 0:
        fail(f"{what} failed (exit code {result.returncode}). See the messages above.", f"{what} નિષ્ફળ. ઉપરના સંદેશા જુઓ.")


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------------ steps ----
def install_backend(with_pdf: bool) -> None:
    stamp = STAMP_DIR / "installed.sha256"
    wanted = file_hash(BACKEND / "pyproject.toml") + (":pdf" if with_pdf else "")
    if stamp.exists() and stamp.read_text().strip() == wanted:
        return
    say(
        "Installing the application's Python packages (first run takes a few minutes)...",
        "એપ્લિકેશનના Python પૅકેજ ઇન્સ્ટોલ થાય છે (પહેલી વાર થોડી મિનિટ લાગશે)...",
    )
    run([PY, "-m", "pip", "install", "--disable-pip-version-check", "-q", "--upgrade", "pip"], BACKEND, "pip upgrade")
    extras = "[pdf]" if with_pdf else ""
    run(
        [PY, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-e", f".{extras}"],
        BACKEND,
        "Package installation",
    )
    if with_pdf:
        say(
            "Downloading the PDF engine (Chromium, about 150 MB, once)...",
            "PDF એન્જિન ડાઉનલોડ થાય છે (લગભગ 150 MB, એક જ વાર)...",
        )
        result = subprocess.run([PY, "-m", "playwright", "install", "chromium"], cwd=BACKEND)  # noqa: S603
        if result.returncode != 0:
            say(
                "PDF engine could not be installed; documents will open as printable pages instead.",
                "PDF એન્જિન ઇન્સ્ટોલ ન થયું; દસ્તાવેજો છાપી શકાય તેવા પાના તરીકે ખુલશે.",
            )
    stamp.write_text(wanted)


def build_web(rebuild: bool) -> None:
    if (WEB_OUT / "index.html").is_file() and not rebuild:
        return
    npm = shutil.which("npm.cmd" if IS_WINDOWS else "npm") or shutil.which("npm")
    if not npm:
        fail(
            "The web app is not built yet and Node.js was not found. Install Node.js LTS from "
            "https://nodejs.org (or copy a ready-made frontend/out folder) and start again.",
            "વેબ એપ હજુ બનાવેલી નથી અને Node.js મળ્યું નથી. https://nodejs.org પરથી Node.js LTS ઇન્સ્ટોલ કરો અને ફરી શરૂ કરો.",
        )
    say("Building the web app (once, about 2 minutes)...", "વેબ એપ બને છે (એક જ વાર, લગભગ 2 મિનિટ)...")
    if not (FRONTEND / "node_modules").is_dir() or rebuild:
        run([npm, "ci", "--no-audit", "--no-fund"], FRONTEND, "npm ci")
    run([npm, "run", "build"], FRONTEND, "Web app build")
    if not (WEB_OUT / "index.html").is_file():
        fail("The web app build did not produce frontend/out/index.html.")


def ensure_env() -> None:
    """Fresh keys on the first run, kept afterwards (the encryption key protects Aadhaar/PAN/bank
    numbers: losing data/settings.env means those fields cannot be read again)."""
    if ENV_FILE.exists():
        return
    from cryptography.fernet import Fernet

    DATA.mkdir(exist_ok=True)
    lines = [
        "# Created by the launcher on first run. KEEP THIS FILE and back it up with the data folder:",
        "# the encryption key below is needed to read Aadhaar, PAN and bank numbers.",
        "SCP_ENVIRONMENT=production",
        "SCP_DEPLOYMENT_MODE=cloud",
        f"SCP_SECRET_KEY={secrets.token_urlsafe(48)}",
        f"SCP_FIELD_ENCRYPTION_KEY={Fernet.generate_key().decode()}",
        "# Database, files and web-app folders are passed by the launcher on every start, so the",
        "# whole folder can be moved or copied to another computer.",
    ]
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    say(f"Created settings with new secret keys: {ENV_FILE}", "નવી ગુપ્ત ચાવીઓ સાથે સેટિંગ ફાઇલ બની. આ ફાઇલ સાચવી રાખો.")


DB_FILE = DATA / "schoolclerk.db"
# Paths are computed from this folder on every start (never stored), so a moved folder keeps working.
CHILD_ENV = {
    **os.environ,
    "SCP_DATABASE_URL": f"sqlite:///{DB_FILE.as_posix()}",
    "SCP_STORAGE_DIR": (DATA / "files").as_posix(),
    "SCP_FRONTEND_DIR": WEB_OUT.as_posix(),
    # A school's own installation is not a hosted subscription: never turn read-only.
    "SCP_BILLING_ENFORCED": "false",
    "PYTHONUTF8": "1",
}


def load_env() -> None:
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            CHILD_ENV.setdefault(key.strip(), value.strip())


def backup_database(keep: int = 10) -> None:
    db = DB_FILE
    if not db.is_file():
        return
    folder = DATA / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    import sqlite3

    target = folder / f"schoolclerk-{datetime.now():%Y%m%d-%H%M%S}.db"
    with sqlite3.connect(db) as src, sqlite3.connect(target) as dst:
        src.backup(dst)  # consistent copy even if a previous run left a journal
    for old in sorted(folder.glob("schoolclerk-*.db"))[:-keep]:
        old.unlink()


def migrate() -> None:
    say("Preparing the database...", "ડેટાબેઝ તૈયાર થાય છે...")
    DATA.mkdir(exist_ok=True)
    run([PY, "-m", "alembic", "upgrade", "head"], BACKEND, "Database migration", env=CHILD_ENV)


def free_port(preferred: int, host: str) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    fail(f"No free port between {preferred} and {preferred + 19}.")
    return preferred


def serve(port: int, host: str, open_browser: bool) -> None:
    url = f"http://127.0.0.1:{port}/"
    server = subprocess.Popen(  # noqa: S603
        [PY, "-m", "uvicorn", "app.asgi:app", "--host", host, "--port", str(port)], cwd=BACKEND, env=CHILD_ENV
    )
    for _ in range(120):
        if server.poll() is not None:
            fail("The server stopped while starting. See the messages above.", "સર્વર શરૂ થતાં બંધ થયું.")
        try:
            with urllib.request.urlopen(url + "api/health", timeout=1) as r:  # noqa: S310 - local URL
                if r.status == 200:
                    break
        except OSError:
            time.sleep(0.5)
    print()
    print("  " + "=" * 62)
    say(f"SCHOOL CLERK PRO is running:  {url}", f"સ્કૂલ ક્લાર્ક પ્રો ચાલુ છે:  {url}")
    if host != "127.0.0.1":
        say(
            f"Other computers on this network can open http://<this computer's IP>:{port}/",
            "આ નેટવર્કનાં બીજાં કમ્પ્યુટર પણ ખોલી શકે છે.",
        )
    say(
        "Keep this window open. Close it (or press Ctrl+C) to stop.",
        "આ વિન્ડો ખુલ્લી રાખો. બંધ કરવા વિન્ડો બંધ કરો અથવા Ctrl+C દબાવો.",
    )
    print("  " + "=" * 62)
    print()
    if open_browser:
        webbrowser.open(url)
    try:
        server.wait()
    except KeyboardInterrupt:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()


def main() -> None:
    ap = argparse.ArgumentParser(description="Start SCHOOL CLERK PRO on this computer")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--rebuild", action="store_true", help="build the web app again")
    ap.add_argument("--no-pdf", action="store_true", help="skip the PDF engine (Chromium) download")
    ap.add_argument("--lan", action="store_true", help="also listen on the local network")
    ap.add_argument("--prepare-only", action="store_true", help="install, build and migrate, then exit")
    args = ap.parse_args()
    if sys.version_info < (3, 12):  # noqa: UP036 - the launcher may be started by an older Python
        fail("Python 3.12 or newer is needed.", "Python 3.12 કે નવું જોઈએ.")

    print()
    say("SCHOOL CLERK PRO — starting", "સ્કૂલ ક્લાર્ક પ્રો — શરૂ થાય છે")
    print()
    install_backend(with_pdf=not args.no_pdf)
    build_web(args.rebuild)
    ensure_env()
    load_env()
    backup_database()
    migrate()
    if args.prepare_only:
        say("Ready.", "તૈયાર.")
        return
    host = "0.0.0.0" if args.lan else "127.0.0.1"  # noqa: S104 - only with the explicit --lan option
    serve(free_port(args.port, host), host, not args.no_browser)


if __name__ == "__main__":
    main()
