"""Lightweight built-in HTTP /health endpoint for Render Web Service hosting ($0/month)."""

from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

logger = logging.getLogger(__name__)


class HealthStatus:
    """Thread-safe status snapshot exposed on GET /health."""

    def __init__(self, interval_seconds: int) -> None:
        self._lock = threading.Lock()
        self._data: dict[str, Any] = {
            "status": "starting",
            "service": "tally-supabase-sheets-sync",
            "interval_seconds": interval_seconds,
            "cycles": 0,
            "last_cycle_ist": None,
            "last_synced": 0,
            "last_skipped": 0,
            "last_errors": 0,
            "last_error_message": None,
        }

    def update(
        self,
        *,
        cycles: int,
        last_cycle_ist: str,
        synced: int,
        skipped: int,
        errors: int,
        error_message: str | None = None,
    ) -> None:
        with self._lock:
            self._data.update(
                {
                    "status": "degraded" if errors > 0 or error_message else "ok",
                    "cycles": cycles,
                    "last_cycle_ist": last_cycle_ist,
                    "last_synced": synced,
                    "last_skipped": skipped,
                    "last_errors": errors,
                    "last_error_message": error_message,
                }
            )

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._data)


def start_health_server(port: int, status: HealthStatus) -> ThreadingHTTPServer:
    """Start a daemon HTTP server on 0.0.0.0:<port> serving / and /health."""

    class _Handler(BaseHTTPRequestHandler):
        def _clean_path(self) -> str:
            return self.path.split("?", 1)[0]

        def do_HEAD(self) -> None:  # noqa: N802
            if self._clean_path() not in ("/", "/health", "/healthz"):
                self.send_response(404)
                self.end_headers()
                return
            payload = json.dumps(status.snapshot()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            if self._clean_path() not in ("/", "/health", "/healthz"):
                self.send_response(404)
                self.end_headers()
                return
            payload = json.dumps(status.snapshot()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Silence noisy per-ping HTTP access logs
            return

    server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    thread = threading.Thread(target=server.serve_forever, name="health-http", daemon=True)
    thread.start()
    logger.info("Health HTTP endpoint listening on port %d (/health).", port)
    return server
