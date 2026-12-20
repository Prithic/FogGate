"""Loopback-only local HTTP dev server wrapping backend.handler.handle_request.

Binds strictly to 127.0.0.1:8080 and routes every request through the exact same
SAM Lambda-compatible handler used in AWS deployments.
"""

from __future__ import annotations

import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from backend.handler import handle_request


class _FogGateHTTPHandler(BaseHTTPRequestHandler):
    def _dispatch(self) -> None:
        parsed = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(parsed.query).items() if v}
        length = int(self.headers.get("Content-Length") or "0")
        body = self.rfile.read(length).decode("utf-8") if length > 0 else ""
        event = {
            "httpMethod": self.command,
            "path": parsed.path,
            "rawPath": parsed.path,
            "queryStringParameters": query,
            "headers": dict(self.headers.items()),
            "body": body,
        }
        res = handle_request(event)
        self.send_response(int(res["statusCode"]))
        for k, v in res.get("headers", {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(res["body"].encode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch()

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._dispatch()

    def log_message(self, format: str, *args: object) -> None:
        print(f"[foggate-api] {format % args}")


def main() -> None:
    os.environ.setdefault("FOGGATE_ENABLE_DEV_ROUTES", "1")
    port = int(os.environ.get("FOGGATE_PORT", "8080"))
    server = ThreadingHTTPServer(("127.0.0.1", port), _FogGateHTTPHandler)
    print(f"FogGate local API listening on http://127.0.0.1:{port} (loopback only)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down FogGate local API.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
