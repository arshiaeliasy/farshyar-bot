"""آزمون‌های بازگشتی دور دوم دیباگ.

هر آزمون، یک باگ واقعیِ پیدا‌شده در دور دوم بازبینی را قفل می‌کند:
نشتی حافظه، نبود قفل در محدودکنندهٔ نرخ، کرش با آکولاد در متن پنل،
نبود سقف حجم بدنه، بی‌پاسخ ماندن سؤال در پیام اول، و قطع اتصال در ۴۰۱.
"""

from __future__ import annotations

import threading
import time
import unittest
import urllib.error
import urllib.request

from base import TempConfigMixin
from farshyar_bot.bot import BotService, IncomingEvent, RateLimiter
from farshyar_bot.config import safe_format
from farshyar_bot.engine import PricingEngine
from farshyar_bot.server import build_server
from farshyar_bot.storage import Session, Storage


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.lock = threading.Lock()

    def send_bot_message(self, conversation_id, text, *, buttons=None, msg_type="TEXT", **kw):
        with self.lock:
            self.sent.append((conversation_id, text))
        return {"conversation_id": conversation_id}


def event(mid: str, text: str, conv: str = "c1") -> IncomingEvent:
    return IncomingEvent(
        event_type="NEW_CHATBOT_MESSAGE",
        conversation_id=conv,
        thread_key="t",
        message_id=mid,
        text=text,
        msg_type="TEXT",
        sender_type="HUMAN",
    )


class TestRateLimiterMemory(unittest.TestCase):
    """باگ: کلیدهای بی‌استفاده هیچ‌وقت پاک نمی‌شدند و حافظه در اجرای ۲۴
    ساعته بی‌مرز رشد می‌کرد."""

    def test_stale_keys_are_evicted_over_time(self) -> None:
        limiter = RateLimiter(per_key_per_minute=6)
        start = 1000.0
        for i in range(5000):
            limiter.allow(f"u{i}", now=start + i * 3.0)
        # پس از ساعتی فعالیت، فقط کاربران فعال اخیر باقی می‌مانند
        self.assertLessEqual(len(limiter._hits), 50, f"حافظه: {len(limiter._hits)}")

    def test_hard_cap_under_burst(self) -> None:
        cap = 500
        limiter = RateLimiter(per_key_per_minute=6, max_keys=cap)
        for i in range(5000):
            limiter.allow(f"b{i}", now=2000.0 + i * 0.0001)
        self.assertLessEqual(
            len(limiter._hits), int(cap * 1.25), f"حافظه: {len(limiter._hits)}"
        )

    def test_rate_limit_still_works_after_sweep(self) -> None:
        limiter = RateLimiter(per_key_per_minute=2)
        now = 1000.0
        self.assertTrue(limiter.allow("k", now=now))
        self.assertTrue(limiter.allow("k", now=now + 1))
        self.assertFalse(limiter.allow("k", now=now + 2))
        # پس از پایان پنجره دوباره مجاز است
        self.assertTrue(limiter.allow("k", now=now + 120))


class TestRateLimiterThreadSafety(unittest.TestCase):
    """باگ: محدودکنندهٔ نرخ قفل نداشت و در وبهوک هم‌زمان شمارش اشتباه می‌شد."""

    def test_concurrent_allows_are_consistent(self) -> None:
        limiter = RateLimiter(per_key_per_minute=100)
        allowed = []
        lock = threading.Lock()

        def worker() -> None:
            for _ in range(50):
                result = limiter.allow("shared", now=1000.0)
                with lock:
                    allowed.append(result)

        threads = [threading.Thread(target=worker) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        # دقیقاً ۱۰۰ درخواست باید مجاز شوند، نه بیشتر و نه کمتر
        self.assertEqual(sum(allowed), 100, f"مجاز: {sum(allowed)} از {len(allowed)}")

    def test_concurrency_does_not_raise(self) -> None:
        limiter = RateLimiter(per_key_per_minute=5)
        errors: list[Exception] = []

        def worker(i: int) -> None:
            try:
                for j in range(100):
                    limiter.allow(f"k{i % 20}", now=1000.0 + j * 0.01)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(errors, [], f"خطاها: {errors[:3]}")


class TestSafeFormat(unittest.TestCase):
    """باگ: یک «{» در متن پنل مدیریت باعث ValueError و کرش کل ربات می‌شد."""

    def test_lone_opening_brace(self) -> None:
        self.assertEqual(safe_format("سلام { متن ناقص", {}), "سلام { متن ناقص")

    def test_lone_closing_brace(self) -> None:
        self.assertEqual(safe_format("پایان }", {}), "پایان }")

    def test_known_placeholder_replaced(self) -> None:
        self.assertEqual(safe_format("سایت: {site_url}", {"site_url": "x.test"}), "سایت: x.test")

    def test_unknown_placeholder_left_alone(self) -> None:
        self.assertEqual(safe_format("{nope}", {"a": 1}), "{nope}")

    def test_empty_template(self) -> None:
        self.assertEqual(safe_format("", {"a": 1}), "")

    def test_nested_braces_do_not_crash(self) -> None:
        for text in ["{{}}", "{a{b}}", "{{{site_url}}}", "}{", "{", "}"]:
            result = safe_format(text, {"site_url": "x"})
            self.assertIsInstance(result, str)


class TestBrokenAdminConfig(TempConfigMixin):
    """باگ: پیکربندی خراب‌شده توسط مدیر، ربات را از کار می‌انداخت."""

    def test_malformed_texts_do_not_crash_engine(self) -> None:
        raw = self.config.raw_settings()
        raw["welcome_message"] = "سلام { ناقص"
        raw["fallback_message"] = "به {site_url مراجعه کنید"
        raw["price_prompt"] = "مدل } را بگویید"
        raw["price_template"] = "قیمت {title} - {unknown}"
        self.config.save_settings(raw)

        engine = PricingEngine(self.config)

        # رندر متن‌ها نباید استثنا بدهد
        for key in ("welcome_message", "fallback_message", "price_prompt", "menu_hint"):
            self.assertIsInstance(self.config.settings.render(key), str, key)

        # موتور در همه مسیرها باید سالم بماند
        for text in ["سلام", "قیمت فرش چنده؟", "قیمت ۷۰۰ شانه", "سؤال نامربوط xyz"]:
            decision = engine.decide(text, Session(conversation_id="x"))
            self.assertIsInstance(decision.text, str)

    def test_empty_site_url_does_not_crash(self) -> None:
        raw = self.config.raw_settings()
        raw["site_url"] = ""
        self.config.save_settings(raw)
        decision = PricingEngine(self.config).decide("سؤال نامربوط", Session(conversation_id="y"))
        self.assertIsInstance(decision.text, str)


class TestFirstMessageAnswered(TempConfigMixin):
    """باگ: مشتری در پیام اول فقط خوشامدگویی می‌گرفت و سؤالش بی‌پاسخ می‌ماند."""

    def setUp(self) -> None:
        super().setUp()
        self.storage = Storage(self.temp_path("first.sqlite3"))
        self.sender = FakeSender()
        self.bot = BotService(self.config, self.storage, self.sender)

    def test_price_question_answered_on_first_message(self) -> None:
        result = self.bot.handle_event(event("m1", "قیمت فرش ۷۰۰ شانه چنده؟", "c-first"))
        self.assertEqual(result.status, "welcome_and_handled")
        self.assertEqual(len(self.sender.sent), 2, "خوشامدگویی + پاسخ قیمت")
        self.assertIn("۷۰۰ شانه", self.sender.sent[1][1])
        self.assertIn("تومان", self.sender.sent[1][1])

    def test_greeting_only_sends_welcome_and_menu(self) -> None:
        result = self.bot.handle_event(event("m2", "سلام", "c-greet"))
        self.assertEqual(result.status, "welcome_sent")
        self.assertEqual(len(self.sender.sent), 2, "خوشامدگویی + منو")

    def test_interest_recorded_from_first_message(self) -> None:
        self.bot.handle_event(event("m3", "قیمت فرش ۱۲۰۰ شانه", "c-int"))
        row = self.storage.conversation("c-int")
        self.assertEqual(row["interested_shane"], 1200)
        self.assertEqual(row["interested_product"], "فرش ماشینی ۱۲۰۰ شانه")


class TestBodySizeAndAuthHandshake(TempConfigMixin):
    """باگ‌ها: بدنهٔ ۸ مگابایتی پذیرفته می‌شد، و پاسخ ۴۰۱ اتصال را قطع می‌کرد."""

    def setUp(self) -> None:
        super().setUp()
        self.storage = Storage(self.temp_path("body.sqlite3"))
        self.bot = BotService(self.config, self.storage, FakeSender())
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

    def test_oversized_body_rejected_with_413(self) -> None:
        big = b'{"x":"' + b"a" * (2 * 1024 * 1024) + b'"}'
        req = urllib.request.Request(
            f"{self.base}/webhook/kenar",
            data=big,
            headers={"Content-Type": "application/json", "Authorization": "test-ident-key"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
        self.assertEqual(status, 413)

    def test_unauthorized_returns_clean_401_with_body(self) -> None:
        """پاسخ ۴۰۱ باید بدنهٔ JSON داشته باشد، نه قطع اتصال."""
        payload = b'{"type":"NEW_CHATBOT_MESSAGE"}'
        req = urllib.request.Request(
            f"{self.base}/webhook/kenar",
            data=payload,
            headers={"Content-Type": "application/json", "Authorization": "wrong"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=15)
            self.fail("باید ۴۰۱ برگرداند")
        except urllib.error.HTTPError as exc:
            try:
                self.assertEqual(exc.code, 401)
                body = exc.read().decode("utf-8")
                self.assertIn("unauthorized", body)
            finally:
                exc.close()

    def test_server_survives_oversized_and_unauthorized(self) -> None:
        # درخواست بزرگ
        big = b'{"x":"' + b"a" * (2 * 1024 * 1024) + b'"}'
        req = urllib.request.Request(
            f"{self.base}/webhook/kenar",
            data=big,
            headers={"Content-Type": "application/json", "Authorization": "k"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=20)
        except urllib.error.HTTPError as exc:
            exc.close()

        # سرور باید سالم باشد
        with urllib.request.urlopen(f"{self.base}/health", timeout=10) as resp:
            self.assertEqual(resp.status, 200)


class TestAdminCannotWipeSettings(TempConfigMixin):
    """باگ: بدنهٔ بزرگ یا خالی در پنل، تنظیمات را با مقدار خالی بازنویسی می‌کرد
    و همهٔ متن‌های ربات از بین می‌رفت."""

    def setUp(self) -> None:
        super().setUp()
        self.storage = Storage(self.temp_path("wipe.sqlite3"))
        self.bot = BotService(self.config, self.storage, FakeSender())
        self.server = build_server(self.config, self.storage, self.bot, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        super().tearDown()

    def _auth(self) -> str:
        import base64

        return "Basic " + base64.b64encode(b"admin:secret").decode()

    def test_oversized_settings_body_does_not_wipe(self) -> None:
        original = self.config.raw_settings()
        big = b'{"site_url":"' + b"a" * (2 * 1024 * 1024) + b'"}'
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/admin/settings",
            data=big,
            headers={"Content-Type": "application/json", "Authorization": self._auth()},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=20)
        except urllib.error.HTTPError as exc:
            exc.close()

        self.assertEqual(self.config.raw_settings(), original, "تنظیمات نباید تغییر کند")

    def test_empty_settings_body_does_not_wipe(self) -> None:
        original = self.config.raw_settings()
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/admin/settings",
            data=b"",
            headers={"Content-Type": "application/json", "Authorization": self._auth()},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=15)
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)
            exc.close()

        self.assertEqual(self.config.raw_settings(), original, "تنظیمات نباید تغییر کند")


if __name__ == "__main__":
    unittest.main()