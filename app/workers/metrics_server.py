"""Минимальный HTTP-сервер /metrics и /healthz для воркеров и scheduler."""

from __future__ import annotations

import logging
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from app import __version__
from app.core.metrics import metrics_content_type, render_metrics

logger = logging.getLogger("addiction.worker.metrics")


class _Handler(BaseHTTPRequestHandler):
    # HTTP/1.0: соединение закрывается после каждого ответа — проще и надёжнее
    # для коротких scrape-запросов Prometheus и healthcheck'ов.
    protocol_version = "HTTP/1.0"

    def do_GET(self) -> None:  # noqa: N802 - имя задано BaseHTTPRequestHandler
        path = urlsplit(self.path).path
        if path == "/metrics":
            body = render_metrics()
            content_type = metrics_content_type()
            status = 200
        elif path == "/healthz":
            body = f'{{"status":"ok","version":"{__version__}"}}'.encode()
            content_type = "application/json"
            status = 200
        else:
            body = b'{"error":"not_found"}'
            content_type = "application/json"
            status = 404
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        logger.debug("metrics_server_access", extra={"event": "metrics_server_access", "error": format % args})


class _MetricsHTTPServer(ThreadingHTTPServer):
    def shutdown_request(self, request: socket.socket) -> None:
        if sys.platform != "win32":
            return super().shutdown_request(request)
        # On Windows an immediate close can reset a loopback response before
        # the peer reads it. Allow a bounded wait for the peer's FIN.
        try:
            request.shutdown(socket.SHUT_WR)
            request.settimeout(0.2)
            request.recv(1)
        except OSError:
            pass
        finally:
            self.close_request(request)


class MetricsServer:
    def __init__(self, port: int, host: str = "0.0.0.0") -> None:
        self._server = _MetricsHTTPServer((host, port), _Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, name="addiction-metrics", daemon=True)

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        try:
            self._server.shutdown()
        finally:
            self._server.server_close()
            self._thread.join(timeout=5)


def start_metrics_server(port: int, host: str = "0.0.0.0") -> MetricsServer | None:
    """Запускает сервер метрик. port=0 отключает сервер (удобно для тестов)."""
    if port <= 0:
        return None
    server = MetricsServer(port, host)
    server.start()
    return server
