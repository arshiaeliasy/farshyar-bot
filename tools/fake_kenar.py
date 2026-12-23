#!/usr/bin/env python3
"""کنار دیوار جعلی — برای آزمون زندهٔ ربات روی ماشین خودتان.

این سرور نقش `open-api.divar.ir` را بازی می‌کند: درخواست‌های ارسال پیام ربات
را می‌پذیرد، در کنسول نشان می‌دهد و پاسخ ۲۰۰ برمی‌گرداند. با این کار می‌توان
کل زنجیرهٔ «وبهوک → موتور قانون‌محور → ارسال پاسخ» را بدون کلید واقعی دیوار
آزمود.

اجرا (ترمینال ۱):
    python tools/fake_kenar.py --port 9000

تنظیم .env برای اتصال ربات به آن (ترمینال ۲):
    FARSHYAR_API_BASE_URL=http://127.0.0.1:9000
    FARSHYAR_WEBHOOK_AUTH_KEY=local-test-ident-key
    FARSHYAR_API_KEY=dummy
    python run.py

اجرای مشتری شبیه‌سازی‌شده (ترمینال ۳):
    python tools/mock_event.py "قیمت فرش ۷۰۰ شانه چنده؟" --conversation c1
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeKenarHandler(BaseHTTPRequestHandler):
    server_version = "FakeKenar/1.0"

    def log_message(self, fmt, *args):  # noqa: D102
        pass

    def _read(self) -> tuple[str, dict]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8", errors="replace") if length else ""
        try:
            body = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            body = {"_raw": raw}
        return raw, body

    def do_POST(self) -> None:  # noqa: N802
        stamp = datetime.now().strftime("%H:%M:%S")
        _, body = self._read()
        api_key = self.headers.get("X-Api-Key") or self.headers.get("x-api-key") or "(none)"
        authorization = self.headers.get("Authorization") or "(none)"

        print(f"\n[{stamp}] ← درخواست از ربات: {self.path}")
        print(f"          X-Api-Key: {api_key}")
        print(f"          Authorization: {authorization}")
        print(f"          type: {body.get('type')!r}")
        print("          متن پیام:")
        for line in str(body.get("text_message", "")).splitlines():
            print(f"            {line}")
        if body.get("buttons"):
            rows = body["buttons"].get("rows", [])
            captions = [b.get("caption") for row in rows for b in row.get("buttons", [])]
            print(f"          دکمه‌ها: {captions}")

        conversation_id = self.path.rstrip("/").split("/")[-2] if "/conversations/" in self.path else "conv"
        response = json.dumps({"conversation_id": conversation_id}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def do_GET(self) -> None:  # noqa: N802
        payload = json.dumps({"status": "ok", "service": "fake-kenar"}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main() -> int:
    parser = argparse.ArgumentParser(description="کنار دیوار جعلی برای آزمون محلی")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9000)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), FakeKenarHandler)
    print("=" * 64)
    print(f" کنار دیوار جعلی روی http://{args.host}:{args.port} اجرا شد")
    print(" درخواست‌های ارسال پیام ربات اینجا نمایش داده می‌شوند.")
    print(" برای توقف: Ctrl+C")
    print("=" * 64)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nمتوقف شد.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
