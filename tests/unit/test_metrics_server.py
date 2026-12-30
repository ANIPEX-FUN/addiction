from __future__ import annotations

import urllib.error
import urllib.request

from app.workers.metrics_server import MetricsServer, start_metrics_server


def test_start_metrics_server_disabled_with_zero_port():
    assert start_metrics_server(0) is None


def test_metrics_server_serves_metrics_healthz_and_404():
    server = MetricsServer(0, host="127.0.0.1")
    server.start()
    try:
        base = f"http://127.0.0.1:{server.port}"
        with urllib.request.urlopen(f"{base}/metrics", timeout=2) as response:
            assert response.status == 200
            assert response.headers["Content-Type"].startswith("text/plain")
            body = response.read().decode()
            assert "worker_up" in body
            assert "upstream_requests_total" in body
        with urllib.request.urlopen(f"{base}/healthz", timeout=2) as response:
            assert response.status == 200
            assert b'"status":"ok"' in response.read()
        try:
            urllib.request.urlopen(f"{base}/nope", timeout=2)
        except urllib.error.HTTPError as exc:
            with exc:
                assert exc.code == 404
                assert b"not_found" in exc.read()
        else:  # pragma: no cover
            raise AssertionError("expected 404")
    finally:
        server.stop()
