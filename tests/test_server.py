"""تست سرور وب‌هوک و پنل مدیریت (با HTTP واقعی روی localhost)."""

from __future__ import annotations

import base64
import json
import threading
import unittest
import urllib.error
import urllib.request

from base import TempConfigMixin
from farshyar_bot.bot import BotService
from farshyar_bot.server import build_server
from farshyar_bot.storage import Storage


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    def send_bot_message(self, conversation_id, text, *, buttons=None, msg_type="TEXT", **kwargs):
        self.sent.append({"conversation_id": conversation_id, "text": text, "buttons": buttons})
        return {"conversation_id": conversation_id}


class TestServer(TempConfigMixin):
    def setUp(self) -> None:
        super().setUp()
        self.storage = Storage(self.temp_path("bot.sqlite3"))
        self.sender = FakeSender()
        self.bot = BotService(self.config, self.storage, self.sender)
        self.server = build_server(self.config, self.storage, self.bot, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        super().tearDown()

    # ------------------------------------------------------------- helpers
    def request(self, path, *, method="GET", body=None, headers=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request_headers = {"Content-Type": "application/json"}
        request_headers.update(headers or {})
        req = urllib.request.Request(
            f"{self.base}{path}", data=data, headers=request_headers, method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.read().decode("utf-8")
            finally:
                exc.close()

    def admin_headers(self) -> dict:
        token = base64.b64encode(b"admin:secret").decode()
        return {"Authorization": f"Basic {token}"}

    def webhook_payload(self, message_id: str, text: str, conversation_id: str = "conv-http") -> dict:
        return {
            "type": "NEW_CHATBOT_MESSAGE",
            "new_chatbot_message": {
                "text": text,
                "id": message_id,
                "conversation": {"id": conversation_id, "type": "BOT"},
                "sender": {"type": "HUMAN"},
                "type": "TEXT",
            },
        }

    # --------------------------------------------------------------- tests
    def test_health_endpoint(self) -> None:
        status, body = self.request("/health")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["status"], "ok")

    def test_head_request_supported(self) -> None:
        """سرویس‌های پایش معمولاً HEAD می‌فرستند."""
        req = urllib.request.Request(f"{self.base}/health", method="HEAD")
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.read(), b"", "پاسخ HEAD نباید بدنه داشته باشد")

    def test_webhook_requires_auth_header(self) -> None:
        status, _ = self.request(
            "/webhook/kenar", method="POST", body=self.webhook_payload("w1", "سلام")
        )
        self.assertEqual(status, 401)
        self.assertEqual(self.sender.sent, [])

    def test_webhook_rejects_wrong_key(self) -> None:
        status, _ = self.request(
            "/webhook/kenar",
            method="POST",
            body=self.webhook_payload("w1", "سلام"),
            headers={"Authorization": "wrong-key"},
        )
        self.assertEqual(status, 401)

    def test_webhook_accepts_valid_event(self) -> None:
        status, body = self.request(
            "/webhook/kenar",
            method="POST",
            body=self.webhook_payload("w2", "سلام"),
            headers={"Authorization": "test-ident-key"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "welcome_sent")
        self.assertEqual(len(self.sender.sent), 2)

    def test_webhook_ignores_unrelated_event(self) -> None:
        status, body = self.request(
            "/webhook/kenar",
            method="POST",
            body={"type": "PAYMENT_TRANSACTION"},
            headers={"Authorization": "test-ident-key"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "ignored")

    def test_admin_requires_auth(self) -> None:
        status, _ = self.request("/admin")
        self.assertEqual(status, 401)

    def test_admin_dashboard_renders(self) -> None:
        status, body = self.request("/admin", headers=self.admin_headers())
        self.assertEqual(status, 200)
        self.assertIn("پنل مدیریت", body)
        self.assertIn("تعداد مشتریان", body)

    def test_admin_pages_render(self) -> None:
        for path in ("/admin/prices", "/admin/faq", "/admin/settings", "/admin/conversations", "/admin/test"):
            status, body = self.request(path, headers=self.admin_headers())
            self.assertEqual(status, 200, f"{path} باید ۲۰۰ برگرداند")
            self.assertIn("<html", body)

    def test_admin_settings_save_persists(self) -> None:
        raw = self.config.raw_settings()
        raw["site_url"] = "https://new-site.test"
        status, body = self.request(
            "/admin/settings",
            method="POST",
            body=raw,
            headers=self.admin_headers(),
        )
        # پاسخ مستقیماً رندر می‌شود (ریدایرکت که هدر احراز هویت را از دست می‌داد)
        self.assertEqual(status, 200)
        self.assertIn("با موفقیت ذخیره شد", body)
        self.assertEqual(self.config.settings.site_url, "https://new-site.test")
        # پس از بارگذاری مجدد هم باقی می‌ماند
        self.config.reload()
        self.assertEqual(self.config.settings.site_url, "https://new-site.test")

    def test_admin_settings_save_requires_auth(self) -> None:
        """ذخیرهٔ تنظیمات بدون احراز هویت باید رد شود."""
        raw = self.config.raw_settings()
        status, _ = self.request("/admin/settings", method="POST", body=raw)
        self.assertEqual(status, 401)
        self.assertEqual(self.config.settings.site_url, raw["site_url"])

    def test_admin_faq_save_roundtrip(self) -> None:
        payload = self.config.raw_faq()
        payload["items"].append(
            {
                "id": "test-faq",
                "title": "سؤال آزمایشی",
                "keywords": ["آزمایشی"],
                "response": "پاسخ آزمایشی",
            }
        )
        status, body = self.request(
            "/admin/faq", method="POST", body=payload, headers=self.admin_headers()
        )
        self.assertEqual(status, 200)
        self.assertIn("ذخیره شد", body)
        self.assertTrue(any(item.id == "test-faq" for item in self.config.faq.items))

    def test_admin_prices_save_rejects_invalid_json_shape(self) -> None:
        before = self.config.catalog.products[0].price_from
        status, body = self.request(
            "/admin/prices",
            method="POST",
            body={"products": []},
            headers=self.admin_headers(),
        )
        self.assertEqual(status, 400)
        self.assertIn("ذخیره ناموفق", body)
        # مقدار قبلی باید دست‌نخورده بماند
        self.assertEqual(self.config.catalog.products[0].price_from, before)

    def test_admin_prices_save_accepts_valid_payload(self) -> None:
        catalog = self.config.raw_catalog()
        catalog["products"][0]["price_from"] = 999000
        status, _ = self.request(
            "/admin/prices",
            method="POST",
            body=catalog,
            headers=self.admin_headers(),
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.config.catalog.products[0].price_from, 999000)

    def test_admin_test_reply_does_not_send_to_divar(self) -> None:
        before = len(self.sender.sent)
        status, body = self.request(
            "/admin/test-reply",
            method="POST",
            body={"text": "قیمت فرش ۷۰۰ شانه"},
            headers=self.admin_headers(),
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(self.sender.sent), before)
        self.assertIn("فرش ماشینی ۷۰۰ شانه", body)
        self.assertIn("product", body)

    def test_static_css_served(self) -> None:
        status, body = self.request("/static/app.css")
        self.assertEqual(status, 200)
        self.assertIn("--accent", body)


if __name__ == "__main__":
    unittest.main()
