"""آزمون‌های بازگشتی دور سوم دیباگ.

هر آزمون یک باگ واقعیِ پیدا‌شده در دور سوم را قفل می‌کند:
ارسال پیام خالی به مشتری، نبود سقف طول پیام، بن‌بست کاتالوگ خالی،
و قیمت نامعتبر (معکوس/منفی).
"""

from __future__ import annotations

import unittest

from base import TempConfigMixin
from farshyar_bot.bot import BotService, IncomingEvent
from farshyar_bot.config import DEFAULT_SETTINGS, safe_format
from farshyar_bot.engine import RULE_FALLBACK, PricingEngine
from farshyar_bot.storage import Session, Storage


class Recorder:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.buttons: list[object] = []

    def send_bot_message(self, conversation_id, text, *, buttons=None, msg_type="TEXT", **kw):
        self.texts.append(text)
        self.buttons.append(buttons)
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


class TestNeverSendEmptyMessage(TempConfigMixin):
    """باگ: حذف یک کلید از تنظیمات (از پنل) باعث ارسال پیام **خالی** به مشتری
    می‌شد. دیوار پیام خالی را رد می‌کند و مشتری بی‌پاسخ می‌ماند."""

    def setUp(self) -> None:
        super().setUp()
        self.storage = Storage(self.temp_path("empty.sqlite3"))
        self.recorder = Recorder()
        self.bot = BotService(self.config, self.storage, self.recorder)

    def _wipe_key(self, key: str) -> None:
        raw = self.config.raw_settings()
        raw.pop(key, None)
        self.config.save_settings(raw)

    def test_every_text_key_has_a_default(self) -> None:
        for key in (
            "welcome_message",
            "menu_hint",
            "price_prompt",
            "price_template",
            "price_template_single",
            "fallback_message",
            "agent_handoff_message",
            "after_hours_message",
            "unknown_media_message",
        ):
            self.assertIn(key, DEFAULT_SETTINGS, f"کلید {key} پیش‌فرض ندارد")
            self.assertTrue(str(DEFAULT_SETTINGS[key]).strip(), f"پیش‌فرض {key} خالی است")

    def test_missing_keys_still_produce_text(self) -> None:
        for key in list(DEFAULT_SETTINGS):
            if key in ("site_url", "shop_name", "phone", "max_message_chars"):
                continue
            self._wipe_key(key)
            rendered = self.config.settings.render(key)
            self.assertTrue(rendered.strip(), f"رندر «{key}» پس از حذف، خالی است")

    def test_completely_empty_settings_never_sends_empty(self) -> None:
        self.config.save_settings({})
        self.recorder.texts.clear()
        self.bot.handle_event(event("e1", "سلام", "conv-empty"))
        self.assertTrue(self.recorder.texts, "هیچ پیامی ارسال نشد")
        for text in self.recorder.texts:
            self.assertTrue(text.strip(), f"پیام خالی ارسال شد: {text!r}")

    def test_missing_price_template_still_answers(self) -> None:
        self._wipe_key("price_template")
        self.recorder.texts.clear()
        self.bot.handle_event(event("e2", "سلام", "conv-pt"))
        self.recorder.texts.clear()
        self.bot.handle_event(event("e3", "قیمت فرش ۷۰۰ شانه", "conv-pt"))
        self.assertTrue(self.recorder.texts)
        for text in self.recorder.texts:
            self.assertTrue(text.strip(), "پیام خالی فرستاده شد")

    def test_missing_fallback_still_points_to_site(self) -> None:
        self._wipe_key("fallback_message")
        engine = PricingEngine(self.config)
        decision = engine.decide("سؤال کاملاً نامربوط xyz", Session(conversation_id="f"))
        self.assertTrue(decision.text.strip())

    def test_empty_engine_text_is_replaced_at_delivery(self) -> None:
        """حتی اگر موتور متن خالی بدهد، لایهٔ ارسال باید جایگزین کند."""
        decision_text = self.bot._prepare_text("")
        self.assertEqual(decision_text, "")
        # مسیر ارسال با متن خالی نباید متن خالی بفرستد
        self.recorder.texts.clear()
        self.bot._deliver(event("e4", "x", "conv-guard"), "", rule_id="unit")
        self.assertTrue(self.recorder.texts)
        self.assertTrue(self.recorder.texts[-1].strip(), "لایهٔ ارسال پیام خالی فرستاد")


class TestMessageLengthLimit(TempConfigMixin):
    """باگ: توضیح یا عنوان بلند، پیامی ۱۶٬۰۰۰ نویسه‌ای می‌ساخت که دیوار
    نمی‌پذیرد."""

    def _delivered(self, text: str, conv: str) -> list[str]:
        storage = Storage(self.temp_path(f"{conv}.sqlite3"))
        recorder = Recorder()
        bot = BotService(self.config, storage, recorder)
        bot.handle_event(event("w", "سلام", conv))
        recorder.texts.clear()
        bot.handle_event(event("m", text, conv))
        return recorder.texts

    def test_long_note_is_truncated(self) -> None:
        cat = self.config.raw_catalog()
        for p in cat["products"]:
            if p["id"] == "carpet-700-shane":
                p["note"] = "توضیح بسیار طولانی. " * 800
        self.config.save_catalog(cat)

        texts = self._delivered("قیمت فرش ۷۰۰ شانه", "long-note")
        self.assertTrue(texts)
        limit = self.config.settings.max_message_chars
        for text in texts:
            self.assertLessEqual(len(text), limit, f"پیام {len(text)} نویسه‌ای فرستاده شد")

    def test_long_title_is_truncated(self) -> None:
        cat = self.config.raw_catalog()
        for p in cat["products"]:
            if p["id"] == "carpet-700-shane":
                p["title"] = "عنوان " * 2000
        self.config.save_catalog(cat)

        texts = self._delivered("قیمت فرش ۷۰۰ شانه", "long-title")
        self.assertTrue(texts)
        limit = self.config.settings.max_message_chars
        for text in texts:
            self.assertLessEqual(len(text), limit)

    def test_truncation_happens_at_word_boundary(self) -> None:
        prepared = self.bot_prepare("کلمه " * 500)
        self.assertLessEqual(len(prepared), self.config.settings.max_message_chars)
        self.assertTrue(prepared.endswith("…"), "نشانهٔ برش باید در انتها باشد")

    def bot_prepare(self, text: str) -> str:
        bot = BotService(self.config, Storage(self.temp_path("prep.sqlite3")), Recorder())
        return bot._prepare_text(text)

    def test_short_text_is_untouched(self) -> None:
        bot = BotService(self.config, Storage(self.temp_path("short.sqlite3")), Recorder())
        self.assertEqual(bot._prepare_text("متن کوتاه"), "متن کوتاه")

    def test_max_message_chars_is_bounded(self) -> None:
        raw = self.config.raw_settings()
        raw["max_message_chars"] = 999999
        self.config.save_settings(raw)
        self.assertLessEqual(self.config.settings.max_message_chars, 4000)

        raw["max_message_chars"] = 0
        self.config.save_settings(raw)
        self.assertGreaterEqual(self.config.settings.max_message_chars, 200)


class TestInvalidPrices(TempConfigMixin):
    """باگ: قیمت معکوس یا منفی، پیام بی‌معنا («از ۹ میلیون تا ۱ میلیون»)
    برای مشتری می‌ساخت."""

    def _set_price(self, frm, to, pid="carpet-700-shane") -> None:
        cat = self.config.raw_catalog()
        for p in cat["products"]:
            if p["id"] == pid:
                p["price_from"] = frm
                p["price_to"] = to
        self.config.save_catalog(cat)

    def test_reversed_range_is_swapped(self) -> None:
        self._set_price(9_000_000, 1_000_000)
        product = next(p for p in self.config.catalog.products if p.id == "carpet-700-shane")
        self.assertLessEqual(product.price_from, product.price_to)
        self.assertEqual(product.price_from, 1_000_000)
        self.assertEqual(product.price_to, 9_000_000)
        self.assertTrue(product.active, "محصول با بازهٔ معکوس باید اصلاح‌شده و فعال بماند")

    def test_negative_price_deactivates_product(self) -> None:
        self._set_price(-500_000, 1_000_000)
        product = next(p for p in self.config.catalog.products if p.id == "carpet-700-shane")
        self.assertFalse(product.active, "محصول با قیمت منفی باید غیرفعال شود")

    def test_zero_price_deactivates_product(self) -> None:
        self._set_price(0, 0)
        product = next(p for p in self.config.catalog.products if p.id == "carpet-700-shane")
        self.assertFalse(product.active, "محصول با قیمت صفر باید غیرفعال شود")

    def test_non_numeric_price_does_not_crash(self) -> None:
        cat = self.config.raw_catalog()
        for p in cat["products"]:
            if p["id"] == "carpet-700-shane":
                p["price_from"] = "نامشخص"
                p["price_to"] = None
        self.config.save_catalog(cat)
        product = next(p for p in self.config.catalog.products if p.id == "carpet-700-shane")
        self.assertIsInstance(product.price_from, int)
        self.assertIsInstance(product.price_to, int)

    def test_no_absurd_message_is_generated(self) -> None:
        """هیچ پیامی نباید بازهٔ معکوس نشان دهد."""
        self._set_price(9_000_000, 1_000_000)
        decision = PricingEngine(self.config).decide("قیمت ۷۰۰ شانه", Session(conversation_id="x"))
        self.assertNotIn("از ۹٬۰۰۰٬۰۰۰ تا ۱٬۰۰۰٬۰۰۰", decision.text)


class TestEmptyCatalog(TempConfigMixin):
    """باگ: با کاتالوگ خالی، ربات می‌پرسید «کدام مدل؟» ولی هیچ مدلی وجود
    نداشت — بن‌بست برای مشتری."""

    def test_empty_catalog_points_to_site(self) -> None:
        self.config.save_catalog({"products": []})
        decision = PricingEngine(self.config).decide("قیمت فرش چنده؟", Session(conversation_id="e"))
        self.assertEqual(decision.rule_id, RULE_FALLBACK)
        self.assertIn(self.config.settings.site_url, decision.text)

    def test_all_inactive_points_to_site(self) -> None:
        cat = self.config.raw_catalog()
        for p in cat["products"]:
            p["active"] = False
        self.config.save_catalog(cat)
        decision = PricingEngine(self.config).decide("قیمت فرش چنده؟", Session(conversation_id="i"))
        self.assertEqual(decision.rule_id, RULE_FALLBACK)

    def test_specific_model_with_empty_catalog_does_not_crash(self) -> None:
        self.config.save_catalog({"products": []})
        decision = PricingEngine(self.config).decide("قیمت فرش ۷۰۰ شانه", Session(conversation_id="s"))
        self.assertTrue(decision.text.strip())


class TestSafeFormatDefaults(unittest.TestCase):
    """تضمین اینکه جایگزینی متن هرگز استثنا نمی‌دهد."""

    def test_missing_context_key_kept(self) -> None:
        self.assertEqual(safe_format("سلام {نام}", {}), "سلام {نام}")

    def test_no_braces(self) -> None:
        self.assertEqual(safe_format("متن ساده", {"a": 1}), "متن ساده")


class TestConfigAutoReload(TempConfigMixin):
    """مسئله: ویرایش مستقیم فایل پیکربندی (با ویرایشگر یا SFTP) تا پیش از
    ری‌استارت اعمال نمی‌شد، در حالی که مستندات گفته بود اعمال می‌شود."""

    def test_direct_file_edit_is_picked_up(self) -> None:
        import json
        import time

        catalog_path = self.config_dir / "products.json"
        payload = json.loads(catalog_path.read_text(encoding="utf-8"))
        for item in payload["products"]:
            if item["id"] == "carpet-700-shane":
                item["price_from"] = 1_111_111
                item["price_to"] = 2_222_222
        # مهر زمانی باید تغییر کند
        time.sleep(0.01)
        catalog_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        changed = self.config.reload_if_changed()
        self.assertTrue(changed, "تغییر فایل تشخیص داده نشد")
        product = next(p for p in self.config.catalog.products if p.id == "carpet-700-shane")
        self.assertEqual(product.price_from, 1_111_111)
        self.assertEqual(product.price_to, 2_222_222)

    def test_no_change_returns_false(self) -> None:
        self.config.reload_if_changed()  # همگام‌سازی وضعیت
        self.assertFalse(self.config.reload_if_changed(), "بدون تغییر نباید بارگذاری شود")

    def test_broken_file_keeps_previous_config(self) -> None:
        """فایل نیمه‌نوشتهٔ خراب نباید سرویس را از کار بیندازد."""
        import time

        original_url = self.config.settings.site_url
        settings_path = self.config_dir / "settings.json"
        time.sleep(0.01)
        settings_path.write_text("{ این JSON خراب است", encoding="utf-8")

        changed = self.config.reload_if_changed()
        self.assertFalse(changed, "فایل خراب نباید بارگذاری شود")
        # پیکربندی قبلی باید دست‌نخورده بماند
        self.assertEqual(self.config.settings.site_url, original_url)
        self.assertTrue(self.config.catalog.active_products(), "کاتالوگ قبلی باید حفظ شود")

    def test_auto_reload_through_bot_service(self) -> None:
        """مسیر واقعی: ویرایش فایل، سپس پردازش یک پیام."""
        import json
        import time

        storage = Storage(self.temp_path("reload.sqlite3"))
        recorder = Recorder()
        bot = BotService(self.config, storage, recorder)

        bot.handle_event(event("r1", "سلام", "conv-reload"))
        recorder.texts.clear()

        catalog_path = self.config_dir / "products.json"
        payload = json.loads(catalog_path.read_text(encoding="utf-8"))
        for item in payload["products"]:
            if item["id"] == "carpet-700-shane":
                item["price_from"] = 9_999_999
                item["price_to"] = 9_999_999
        time.sleep(0.01)
        catalog_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        bot.handle_event(event("r2", "قیمت فرش ۷۰۰ شانه", "conv-reload"))
        sent = "\n".join(recorder.texts)
        self.assertIn("۹٬۹۹۹٬۹۹۹", sent, "قیمت جدید اعمال نشد")


if __name__ == "__main__":
    unittest.main()