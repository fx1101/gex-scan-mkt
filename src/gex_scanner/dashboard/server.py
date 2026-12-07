# SPDX-License-Identifier: Apache-2.0
"""Local read-only dashboard plus an incoming TradingView webhook."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from gex_scanner.alerts.webhooks import ingest_tradingview
from gex_scanner.dashboard.render import render_index, render_symbol
from gex_scanner.store.sqlite import SnapshotStore


class LiveRefresher:
    """Re-scan a live Cboe universe on a fixed clock while the server runs.

    One loop thread, one lock: a cycle that is still running when the next
    tick arrives is skipped rather than queued. Every failure is logged and
    the last good rows stay in SQLite.
    """

    def __init__(
        self,
        store: SnapshotStore,
        *,
        universe: Path | str,
        interval_seconds: float,
        sleep_seconds: float = 1.5,
    ) -> None:
        self.store = store
        self.universe = Path(universe)
        self.interval_seconds = float(interval_seconds)
        self.sleep_seconds = float(sleep_seconds)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.last_started: str | None = None
        self.last_finished: str | None = None
        self.last_error: str | None = None
        self.last_rows: int = 0
        self.cycles: int = 0
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._loop, name="live-refresher", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.run_once()
            self._stop.wait(self.interval_seconds)

    def run_once(self) -> None:
        from gex_scanner.scanner.live import live_scan

        if not self._lock.acquire(blocking=False):
            return
        try:
            self.last_started = time.strftime("%Y-%m-%d %H:%M:%S %Z")
            result = live_scan(
                self.store,
                universe_path=self.universe,
                sleep_seconds=self.sleep_seconds,
            )
            self.last_rows = len(result.rows)
            self.last_error = None
            self.cycles += 1
        except Exception as exc:  # noqa: BLE001 - a bad cycle must not kill the loop
            self.last_error = f"{type(exc).__name__}: {exc}"
        finally:
            self.last_finished = time.strftime("%Y-%m-%d %H:%M:%S %Z")
            self._lock.release()

    def status(self) -> dict[str, object]:
        return {
            "interval_seconds": self.interval_seconds,
            "cycles": self.cycles,
            "last_started": self.last_started,
            "last_finished": self.last_finished,
            "last_rows": self.last_rows,
            "last_error": self.last_error,
            "running": bool(self.thread and self.thread.is_alive()),
        }


class DashboardHandler(BaseHTTPRequestHandler):
    store: SnapshotStore
    refresher: "LiveRefresher | None" = None

    def log_message(self, fmt: str, *args) -> None:
        return

    def _send(self, status: int, body: str, content_type: str = "text/html; charset=utf-8") -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            status = self.refresher.status() if self.refresher else None
            self._send(200, render_index(self.store.latest_rows(), refresh=status))
            return
        if parsed.path == "/api/status":
            status = self.refresher.status() if self.refresher else {"running": False}
            self._send(200, json.dumps(status), content_type="application/json")
            return
        prefix = "/symbol/"
        if parsed.path.startswith(prefix):
            symbol = unquote(parsed.path[len(prefix) :]).upper()
            row = self.store.latest(symbol)
            if row is None:
                self._send(404, "not found")
                return
            expiry = parse_qs(parsed.query).get("expiry", ["all"])[0]
            self._send(200, render_symbol(row, expiry=expiry))
            return
        self._send(404, "not found")

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path != "/hooks/tradingview":
            self._send(404, "not found")
            return
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            event = ingest_tradingview(json.loads(raw.decode("utf-8")))
        except (ValueError, json.JSONDecodeError) as exc:
            self._send(400, str(exc))
            return
        self.store.save_alert(event)
        self._send(204, "")


def serve(
    store: SnapshotStore,
    host: str = "127.0.0.1",
    port: int = 8765,
    refresher: "LiveRefresher | None" = None,
) -> None:
    DashboardHandler.store = store
    DashboardHandler.refresher = refresher
    server = ThreadingHTTPServer((host, port), DashboardHandler)
    if refresher is not None:
        refresher.start()
    try:
        server.serve_forever()
    finally:
        if refresher is not None:
            refresher.stop()
