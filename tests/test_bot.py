"""تست هستهٔ ربات: خوشامدگویی، جلوگیری از تکرار، ثبت اطلاعات و محدودیت نرخ."""

from __future__ import annotations

import unittest

from base import TempConfigMixin
from farshyar_bot.bot import BotService, IncomingEvent, RateLimiter, parse_event
from farshyar_bot.storage import Storage


class FakeSender:
    """جایگزین کلاینت کنار دیوار برای تست."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.fail_with: Exception | None = None

    def send_bot_message(self, conversation_id, text, *, buttons=None, msg_type="TEXT", **kwargs):
        if self.fail_with is not None:
            raise self.fail_with
        record = {"conversation_id": conversation_id, "text": text, "buttons": buttons}
        self.sent.append(record)
        return {"conversation_id": conversation_id}

    def send_bot_message_to_user(self, user_id, text, *, buttons=None, **kwargs):  # pragma: no cover
        self.sent.append({"user_id": user_id, "text": text})
        return {}


def make_event(**overrides) -> IncomingEvent:
    base = dict(
        event_type="NEW_CHATBOT_MESSAGE",
        conversation_id="conv-1",
        thread_key="post-1",
        user_id="user-1",
        message_id="msg-1",
        text="سلام",
        msg_type="TEXT",
        sender_type="HUMAN",
    )
    base.update(overrides)
    return IncomingEvent(**base)  # type: ignore[arg-type]


class TestParseEvent(unittest.TestCase):
    def test_parse_chatbot_message(self) -> None:
        payload = {
            "type": "NEW_CHATBOT_MESSAGE",
            "new_chatbot_message": {
                "text": "سلام",
                "id": 12345,
                "conversation": {"id": "conv-9", "type": "BOT"},
                "sender": {"type": "HUMAN"},
                "type": "TEXT",
                "sent_at": 1729429926140000,
            },
        }
        event = parse_event(payload)
        self.assertIsNotNone(event)
        self.assertEqual(event.conversation_id, "conv-9")
        self.assertEqual(event.text, "سلام")
        self.assertEqual(event.message_id, "12345")
        self.assertEqual(event.sender_type, "HUMAN")
        self.assertEqual(event.msg_type, "TEXT")

    def test_parse_post_conversation_message(self) -> None:
        payload = {
            "type": "NEW_MESSAGE",
            "new_message": {
                "id": "e7a08a2c",
                "conversation": {"id": "conv-7", "type": "POST", "post_token": "gZd7omnS"},
                "sender": {"side": "BUYER", "type": "HUMAN"},
                "type": "TEXT",
                "text": "قیمت؟",
            },
        }
        event = parse_event(payload)
        self.assertIsNotNone(event)
        self.assertEqual(event.post_token, "gZd7omnS")
        self.assertEqual(event.thread_key, "gZd7omnS")
        self.assertEqual(event.sender_side, "BUYER")

    def test_parse_unknown_payload(self) -> None:
        self.assertIsNone(parse_event({"type": "PAYMENT_TRANSACTION"}))
        self.assertIsNone(parse_event({}))

    def test_non_text_message_parsed(self) -> None:
        payload = {
            "type": "NEW_CHATBOT_MESSAGE",
            "new_chatbot_message": {
                "id": "m2",
                "conversation": {"id": "conv-2", "type": "BOT"},
                "sender": {"type": "HUMAN"},
                "type": "IMAGE",
                "image_data": {"link": "https://example.com/a.jpg"},
            },
        }
        event = parse_event(payload)
        self.assertIsNotNone(event)
        self.assertEqual(event.msg_type, "IMAGE")
        self.assertEqual(event.text, "")


class TestRateLimiter(unittest.TestCase):
    def test_allows_up_to_limit(self) -> None:
        limiter = RateLimiter(per_key_per_minute=3)
        now = 1000.0
        self.assertTrue(limiter.allow("k", now=now))
        self.assertTrue(limiter.allow("k", now=now + 1))
        self.assertTrue(limiter.allow("k", now=now + 2))
        self.assertFalse(limiter.allow("k", now=now + 3))
        # پس از پایان پنجره دوباره مجاز می‌شود
        self.assertTrue(limiter.allow("k", now=now + 61))


class TestBotService(TempConfigMixin):
    def setUp(self) -> None:
        super().setUp()
        self.storage = Storage(self.temp_path("bot.sqlite3"))
        self.sender = FakeSender()
        self.bot = BotService(self.config, self.storage, self.sender)

    # ------------------------------------------------------- خوشامدگویی
    def test_first_message_sends_welcome_and_menu(self) -> None:
        result = self.bot.handle_event(make_event(text="سلام"))
        self.assertEqual(result.status, "welcome_sent")
        self.assertEqual(len(self.sender.sent), 2)
        self.assertIn(self.config.settings.shop_name, self.sender.sent[0]["text"])
        self.assertIsNotNone(self.sender.sent[1]["buttons"])

    def test_welcome_is_sent_only_once(self) -> None:
        self.bot.handle_event(make_event(message_id="m1", text="سلام"))
        self.bot.handle_event(make_event(message_id="m2", text="قیمت ۷۰۰ شانه"))
        # دو پیام اول خوشامدگویی + منو، سپس یک پاسخ قیمت
        self.assertEqual(len(self.sender.sent), 3)

    # ---------------------------------------------------------- تکرار
    def test_duplicate_message_is_ignored(self) -> None:
        first = self.bot.handle_event(make_event(message_id="dup", text="سلام"))
        second = self.bot.handle_event(make_event(message_id="dup", text="سلام"))
        self.assertEqual(first.status, "welcome_sent")
        self.assertEqual(second.status, "duplicate")
        self.assertEqual(len(self.sender.sent), 2)

    def test_bot_messages_are_ignored(self) -> None:
        result = self.bot.handle_event(make_event(sender_type="BOT", message_id="mb"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(self.sender.sent, [])

    # ---------------------------------------------------- ثبت اطلاعات
    def test_interest_is_recorded(self) -> None:
        self.bot.handle_event(make_event(message_id="i1", text="سلام"))
        self.bot.handle_event(make_event(message_id="i2", text="قیمت فرش ۹ متری"))
        rows = self.storage.recent_conversations(limit=5)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["interested_product"], "فرش ۹ متری")
        self.assertEqual(rows[0]["interested_size_m"], 9)

    def test_stats_counters(self) -> None:
        self.bot.handle_event(make_event(message_id="s1", text="سلام"))
        summary = self.storage.summary()
        self.assertEqual(summary["conversations"], 1)
        self.assertEqual(summary["incoming_messages"], 1)
        self.assertEqual(summary["outgoing_messages"], 2)
        self.assertEqual(summary["send_errors"], 0)

    def test_handoff_is_recorded(self) -> None:
        self.bot.handle_event(make_event(message_id="h0", text="سلام"))
        self.bot.handle_event(make_event(message_id="h1", text="با کارشناس وصل شوید"))
        rows = self.storage.recent_conversations(limit=5)
        self.assertEqual(rows[0]["handoff_requested"], 1)

    # -------------------------------------------------- محدودیت و خطا
    def test_rate_limit_blocks_excess_messages(self) -> None:
        self.bot.limiter = RateLimiter(per_key_per_minute=2)
        self.bot.handle_event(make_event(message_id="r0", text="سلام"))
        self.bot.handle_event(make_event(message_id="r1", text="قیمت ۷۰۰ شانه"))
        result = self.bot.handle_event(make_event(message_id="r2", text="قیمت ۱۲۰۰ شانه"))
        self.assertEqual(result.status, "rate_limited")

    def test_reply_failure_is_reported_not_crashed(self) -> None:
        from farshyar_bot.kenar import KenarError

        self.sender.fail_with = KenarError("boom")
        result = self.bot.handle_event(make_event(message_id="f1", text="سلام"))
        self.assertEqual(result.status, "reply_failed")

    def test_failed_sends_are_not_counted_as_replies(self) -> None:
        """خطاهای ارسال نباید در آمار «پاسخ‌های ارسالی» شمرده شوند."""
        from farshyar_bot.kenar import KenarError

        self.sender.fail_with = KenarError("boom")
        self.bot.handle_event(make_event(message_id="g1", text="سلام"))

        summary = self.storage.summary()
        self.assertEqual(summary["outgoing_messages"], 0, "پاسخ ناموفق نباید شمرده شود")
        self.assertGreaterEqual(summary["send_errors"], 1, "خطای ارسال باید ثبت شود")

        # پس از موفق شدن ارسال، پاسخ‌ها درست شمرده می‌شوند
        self.sender.fail_with = None
        self.bot.handle_event(make_event(message_id="g2", text="قیمت ۷۰۰ شانه"))
        summary = self.storage.summary()
        self.assertEqual(summary["outgoing_messages"], 1)

    # ------------------------------------------------------ اعتبارسنجی
    def test_webhook_auth_verification(self) -> None:
        self.assertTrue(self.bot.verify_webhook_auth("test-ident-key"))
        self.assertFalse(self.bot.verify_webhook_auth("wrong"))
        self.assertFalse(self.bot.verify_webhook_auth(None))

    def test_webhook_auth_requires_configuration(self) -> None:
        self.config.secrets.webhook_auth_key = ""
        self.assertFalse(self.bot.verify_webhook_auth("anything"))

    def test_handle_payload_end_to_end(self) -> None:
        payload = {
            "type": "NEW_CHATBOT_MESSAGE",
            "new_chatbot_message": {
                "text": "قیمت فرش ۷۰۰ شانه",
                "id": "p1",
                "conversation": {"id": "conv-p", "type": "BOT"},
                "sender": {"type": "HUMAN"},
                "type": "TEXT",
            },
        }
        # پیام اول حاوی سؤال است: خوشامدگویی + پاسخ سؤال، در همان پیام اول
        result = self.bot.handle_payload(payload)
        self.assertEqual(result.status, "welcome_and_handled")
        self.assertEqual(len(self.sender.sent), 2)
        self.assertIn("۷۰۰ شانه", self.sender.sent[1]["text"])
        self.assertIn(self.config.settings.site_url, self.sender.sent[1]["text"])

        # پیام دوم در همان مکالمه
        result2 = self.bot.handle_payload(
            {
                "type": "NEW_CHATBOT_MESSAGE",
                "new_chatbot_message": {
                    "text": "قیمت فرش ۱۲۰۰ شانه",
                    "id": "p2",
                    "conversation": {"id": "conv-p", "type": "BOT"},
                    "sender": {"type": "HUMAN"},
                    "type": "TEXT",
                },
            }
        )
        self.assertEqual(result2.status, "handled")
        self.assertIn("۱۲۰۰ شانه", result2.decision.text)


if __name__ == "__main__":
    unittest.main()
