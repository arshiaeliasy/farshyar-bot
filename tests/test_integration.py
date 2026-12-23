"""آزمون یکپارچه: کل زنجیره از رویداد دیوار تا ارسال واقعی HTTP.

در این آزمون یک «کنار دیوار جعلی» بالا می‌آید که درخواست‌های ارسال پیام را
دریافت و ثبت می‌کند. سپس رویداد وبهوک واقعی به سرور ربات فرستاده می‌شود و
بررسی می‌کنیم که:

۱. ربات رویداد را بپذیرد،
۲. موتور قانون‌محور پاسخ درست بسازد،
۳. پاسخ با درخواست HTTP واقعی به (کنار جعلی) ارسال شود،
۴. بدنه، هدرها و ساختار دکمه‌ها مطابق مستندات رسمی باشد،
۵. اطلاعات در دیتابیس ثبت شود.
"""

from __future__ import annotations

import base64
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from base import TempConfigMixin
from farshyar_bot.bot import BotService
from farshyar_bot.kenar import KenarClient
from farshyar_bot.server import build_server
from farshyar_bot.storage import Storage


class MockKenarHandler(BaseHTTPRequestHandler):
    """کنار دیوار جعلی: درخواست ارسال پیام را ثبت و پاسخ ۲۰۰ می‌دهد."""

    received: list[dict] = []
    status_to_return = 200
    response_body: dict | None = None
    server_version = "MockKenar/1.0"

    def log_message(self, fmt, *args):  # noqa: D102
        pass

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8", errors="replace") if length else ""
        try:
            body = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            body = raw
        type(self).received.append(
            {
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": body,
            }
        )
        status = type(self).status_to_return
        payload = type(self).response_body
        if payload is None:
            payload = {"conversation_id": "mock-conv"}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class IntegrationTestBase(TempConfigMixin):
    def setUp(self) -> None:
        super().setUp()
        MockKenarHandler.received = []
        MockKenarHandler.status_to_return = 200
        MockKenarHandler.response_body = None

        self.mock = ThreadingHTTPServer(("127.0.0.1", 0), MockKenarHandler)
        self.mock_port = self.mock.server_address[1]
        self.mock_thread = threading.Thread(target=self.mock.serve_forever, daemon=True)
        self.mock_thread.start()

        self.storage = Storage(self.temp_path("bot.sqlite3"))
        self.client = KenarClient(
            "test-api-key",
            base_url=f"http://127.0.0.1:{self.mock_port}",
            legacy_base_url=f"http://127.0.0.1:{self.mock_port}",
            max_retries=1,
        )
        self.bot = BotService(self.config, self.storage, self.client)

        self.server = build_server(self.config, self.storage, self.bot, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.mock.shutdown()
        self.mock.server_close()
        self.mock_thread.join(timeout=5)
        super().tearDown()

    # ------------------------------------------------------------- helpers
    def request(self, path, *, method="GET", body=None, headers=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request_headers = {"Content-Type": "application/json"}
        request_headers.update(headers or {})
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=request_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.read().decode("utf-8")
            finally:
                exc.close()

    def send_event(self, text, *, conversation_id="conv-int", message_id="m-1"):
        payload = {
            "type": "NEW_CHATBOT_MESSAGE",
            "new_chatbot_message": {
                "text": text,
                "id": message_id,
                "conversation": {"id": conversation_id, "type": "BOT"},
                "sender": {"type": "HUMAN"},
                "type": "TEXT",
                "sent_at": 1729429926140000,
            },
        }
        status, body = self.request(
            "/webhook/kenar",
            method="POST",
            body=payload,
            headers={"Authorization": "test-ident-key"},
        )
        return status, json.loads(body)

    def admin_headers(self) -> dict:
        token = base64.b64encode(b"admin:secret").decode()
        return {"Authorization": f"Basic {token}"}


class TestFullChain(IntegrationTestBase):
    def test_price_question_full_chain(self) -> None:
        """پیام قیمت باید به یک درخواست HTTP واقعی با متن درست منتهی شود."""
        # پیام اول: خوشامدگویی
        status, _ = self.send_event("سلام", message_id="w1")
        self.assertEqual(status, 200)
        self.assertEqual(len(MockKenarHandler.received), 2, "خوشامدگویی + منو")

        # پیام دوم: سؤال قیمت
        status, result = self.send_event("قیمت فرش ۷۰۰ شانه چنده؟", message_id="q1")
        self.assertEqual(status, 200)
        self.assertEqual(result["status"], "handled")
        self.assertEqual(result["detail"], "product")

        # درخواست سوم همان پاسخ قیمت است
        self.assertEqual(len(MockKenarHandler.received), 3)
        sent = MockKenarHandler.received[-1]

        # ۱) مسیر درست طبق مستندات رسمی
        self.assertEqual(
            sent["path"],
            "/v1/open-platform/chat/bot/conversations/conv-int/messages",
        )
        # ۲) هدرها
        self.assertEqual(sent["headers"].get("x-api-key"), "test-api-key")
        self.assertEqual(sent["headers"].get("content-type"), "application/json; charset=utf-8")
        # ۳) بدنه طبق مستندات
        self.assertEqual(sent["body"]["type"], "TEXT")
        self.assertIn("۷۰۰ شانه", sent["body"]["text_message"])
        self.assertIn("۳٬۵۰۰٬۰۰۰", sent["body"]["text_message"])
        self.assertIn("https://farshyar.ir", sent["body"]["text_message"])
        self.assertIn("buttons", sent["body"])

    def test_buttons_structure_matches_api_contract(self) -> None:
        self.send_event("سلام", message_id="b1")
        menu = MockKenarHandler.received[1]
        buttons = menu["body"]["buttons"]
        self.assertIn("rows", buttons)
        self.assertTrue(buttons["rows"])
        for row in buttons["rows"]:
            self.assertIn("buttons", row)
            self.assertLessEqual(len(row["buttons"]), 3, "حداکثر ۳ دکمه در هر ردیف")
            for button in row["buttons"]:
                self.assertIn("caption", button)
                self.assertIn("action", button)
                action = button["action"]
                self.assertTrue(
                    "open_direct_link" in action or "open_server_link" in action,
                    f"اکشن نامعتبر: {action}",
                )

    def test_button_click_keyword_triggers_product(self) -> None:
        """کلیک روی دکمهٔ منو یک متن کلیدواژه می‌فرستد و باید قیمت بدهد."""
        self.send_event("سلام", message_id="k0")
        before = len(MockKenarHandler.received)
        _, result = self.send_event("قیمت فرش ۹ متری", message_id="k1")
        self.assertEqual(result["detail"], "product")
        self.assertEqual(len(MockKenarHandler.received), before + 1)
        self.assertIn("۹ متری", MockKenarHandler.received[-1]["body"]["text_message"])

    def test_out_of_scope_sends_site_link(self) -> None:
        self.send_event("سلام", message_id="o0")
        before = len(MockKenarHandler.received)
        _, result = self.send_event("شماره واتساپتون چنده؟", message_id="o1")
        self.assertEqual(result["detail"], "fallback")
        text = MockKenarHandler.received[before]["body"]["text_message"]
        self.assertIn("https://farshyar.ir", text)

    def test_duplicate_event_sends_only_once(self) -> None:
        self.send_event("سلام", message_id="d0")
        self.send_event("قیمت ۷۰۰ شانه", message_id="d1")
        count_after_first = len(MockKenarHandler.received)
        # همان پیام دوباره فرستاده می‌شود (دیوار ممکن است تکرار کند)
        _, result = self.send_event("قیمت ۷۰۰ شانه", message_id="d1")
        self.assertEqual(result["status"], "duplicate")
        self.assertEqual(len(MockKenarHandler.received), count_after_first, "نباید پاسخ تکراری بفرستد")

    def test_bot_echo_does_not_loop(self) -> None:
        """پیام از طرف ربات نباید پاسخ بگیرد (جلوگیری از حلقه)."""
        payload = {
            "type": "NEW_CHATBOT_MESSAGE",
            "new_chatbot_message": {
                "text": "قیمت فرش ۷۰۰ شانه",
                "id": "bot-1",
                "conversation": {"id": "conv-loop", "type": "BOT"},
                "sender": {"type": "BOT"},
                "type": "TEXT",
            },
        }
        _, body = self.request(
            "/webhook/kenar",
            method="POST",
            body=payload,
            headers={"Authorization": "test-ident-key"},
        )
        self.assertEqual(json.loads(body)["status"], "ignored")
        self.assertEqual(MockKenarHandler.received, [])

    def test_data_recorded_end_to_end(self) -> None:
        self.send_event("سلام", message_id="r0")
        self.send_event("قیمت فرش ۱۲۰۰ شانه", message_id="r1")
        rows = self.storage.recent_conversations(limit=10)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["interested_product"], "فرش ماشینی ۱۲۰۰ شانه")
        self.assertEqual(rows[0]["interested_shane"], 1200)
        summary = self.storage.summary()
        self.assertEqual(summary["incoming_messages"], 2)
        self.assertEqual(summary["outgoing_messages"], 3)  # خوشامدگویی + منو + قیمت
        self.assertEqual(summary["send_errors"], 0)

    def test_auth_failure_is_recorded_as_error(self) -> None:
        """اگر دیوار درخواست را رد کند، نباید به‌عنوان پاسخ موفق شمرده شود."""
        MockKenarHandler.status_to_return = 403
        MockKenarHandler.response_body = {"error": "forbidden"}
        status, result = self.send_event("سلام", message_id="a1")
        self.assertEqual(status, 200)
        self.assertEqual(result["status"], "reply_failed")
        summary = self.storage.summary()
        self.assertEqual(summary["outgoing_messages"], 0)
        self.assertGreaterEqual(summary["send_errors"], 1)
        # خطا باید در تاریخچهٔ مکالمه قابل مشاهده باشد
        messages = self.storage.conversation_messages("conv-int")
        self.assertTrue(any(m["msg_type"] == "ERROR" for m in messages))

    def test_rate_limit_returns_429_from_kenar_is_handled(self) -> None:
        """خطای ۴۲۹ نباید باعث کرش شود."""
        MockKenarHandler.status_to_return = 429
        MockKenarHandler.response_body = {"error": "too many requests"}
        status, result = self.send_event("سلام", message_id="rl1")
        self.assertEqual(status, 200)
        self.assertEqual(result["status"], "reply_failed")

    def test_admin_shows_conversation_after_real_flow(self) -> None:
        self.send_event("سلام", message_id="ad0")
        self.send_event("قیمت فرش ۹ متری", message_id="ad1")
        status, body = self.request("/admin/conversations", headers=self.admin_headers())
        self.assertEqual(status, 200)
        self.assertIn("فرش ۹ متری", body)
        status, body = self.request("/admin/conversation?id=conv-int", headers=self.admin_headers())
        self.assertEqual(status, 200)
        self.assertIn("مشتری", body)
        self.assertIn("ربات", body)

    def test_malformed_webhook_body_is_safe(self) -> None:
        req = urllib.request.Request(
            f"{self.base}/webhook/kenar",
            data=b"not-json-at-all",
            headers={"Content-Type": "application/json", "Authorization": "test-ident-key"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(resp.read().decode())["status"], "ignored")


if __name__ == "__main__":
    unittest.main()
