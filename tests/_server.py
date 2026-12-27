"""Shared self-contained server harness for fake-toko automated tests."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def http_json(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None) -> tuple[int, dict | str]:
    import json

    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = dict(headers or {})
    if data is not None and "Content-Type" not in req_headers:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw)
            except Exception:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw


@contextmanager
def run_server(extra_env: dict[str, str] | None = None) -> Iterator[tuple[str, str]]:
    """Spawn uvicorn serving app.main:app on a free loopback port with a temp SQLite DB."""
    port = free_port()
    with tempfile.TemporaryDirectory(prefix="fake-toko-test-") as td:
        db_path = os.path.join(td, "toko.sqlite")
        env = os.environ.copy()
        env.update(
            {
                "TOKO_BIND": "127.0.0.1",
                "TOKO_PORT": str(port),
                "TOKO_SQLITE_PATH": db_path,
                "TOKO_S3_MODE": "memory",
                "TOKO_PULL_INTERVAL_SEC": "0",
                "TOKO_CONTROL": "1",
                "TOKO_SEED_PROFILE": "toko_erp",
            }
        )
        if extra_env:
            env.update(extra_env)

        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--workers",
                "1",
                "--log-level",
                "warning",
            ],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            deadline = time.time() + 15
            ready = False
            while time.time() < deadline:
                if proc.poll() is not None:
                    out, err = proc.communicate(timeout=2)
                    raise RuntimeError(f"server exited early: {err.decode(errors='replace')} {out.decode(errors='replace')}")
                try:
                    st, _ = http_json(f"{base}/healthz")
                    if st == 200:
                        ready = True
                        break
                except Exception:
                    time.sleep(0.1)
            if not ready:
                raise RuntimeError("fake-toko server failed to become ready in 15s")
            yield base, db_path
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
