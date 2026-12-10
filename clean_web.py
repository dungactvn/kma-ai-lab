"""Serve the clean PSCA workbench on the local machine."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path

import psca_clean_web


STATIC = Path(__file__).resolve().parent / "static"
ASSETS = {
    "/": ("clean.html", "text/html; charset=utf-8"),
    "/static/clean.js": ("clean.js", "text/javascript; charset=utf-8"),
    "/static/app.css": ("app.css", "text/css; charset=utf-8"),
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_payload(self, code, value, mime="application/json; charset=utf-8"):
        body = value if isinstance(value, bytes) else json.dumps(value).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def origin(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        if host in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            return f"http://{host}"
        return None

    def do_GET(self):
        if self.origin() is None:
            return self.send_payload(403, {"error": "Host không được phép."})
        if self.path == "/api/psca-clean":
            return self.send_payload(200, psca_clean_web.status())
        asset = ASSETS.get(self.path)
        if asset is None:
            return self.send_payload(404, {"error": "Không tìm thấy đường dẫn."})
        name, mime = asset
        try:
            body = (STATIC / name).read_bytes()
        except OSError:
            return self.send_payload(500, {"error": f"Thiếu tệp giao diện {name}."})
        return self.send_payload(200, body, mime)

    def do_POST(self):
        origin = self.origin()
        if origin is None or self.headers.get("Origin") != origin:
            return self.send_payload(403, {"error": "Yêu cầu phải đến từ trang KMAI cục bộ."})
        if self.path != "/api/psca-clean":
            return self.send_payload(404, {"error": "Không tìm thấy đường dẫn."})
        if self.headers.get_content_type() != "application/json":
            return self.send_payload(415, {"error": "Yêu cầu phải là JSON."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 2048:
                raise ValueError
            self.connection.settimeout(5)
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict) or payload.get("mode") not in ("bm25", "hybrid", "local"):
                raise ValueError
        except (ValueError, OSError, RecursionError):
            return self.send_payload(400, {"error": "Cấu hình truy hồi không hợp lệ."})
        return self.send_payload(*psca_clean_web.start(payload))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8767)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Cổng phải nằm từ 1 đến 65535.")
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as exc:
        parser.exit(1, f"Không mở được máy chủ cục bộ: {exc}\n")
    with server:
        print(f"KMAI · Thực nghiệm sạch: http://127.0.0.1:{args.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
