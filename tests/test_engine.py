"""تست موتور قانون‌محور و نرمال‌سازی متن فارسی."""

from __future__ import annotations

import unittest

from base import TempConfigMixin
from farshyar_bot.engine import (
    RULE_FAQ,
    RULE_FALLBACK,
    RULE_GREETING,
    RULE_HANDOFF,
    RULE_MEDIA,
    RULE_PRICE_PROMPT,
    RULE_PRODUCT,
    PricingEngine,
)
from farshyar_bot.normalizer import (
    extract_shane,
    extract_size_m,
    is_greeting,
    is_price_question,
    normalize,
)
from farshyar_bot.storage import Session


class TestNormalizer(unittest.TestCase):
    def test_persian_and_arabic_digits(self) -> None:
        self.assertEqual(normalize("۷۰۰"), "700")
        self.assertEqual(normalize("٩ مترى"), "9 متری")

    def test_arabic_letters_normalised(self) -> None:
        # ي عربی و ك عربی باید به ی و ک فارسی تبدیل شوند
        self.assertEqual(normalize("فرش كاشان"), "فرش کاشان")
        self.assertEqual(normalize("قيمت"), "قیمت")

    def test_half_space_becomes_space(self) -> None:
        self.assertEqual(normalize("فوق‌تخفیفی"), "فوق تخفیفی")

    def test_extract_shane(self) -> None:
        self.assertEqual(extract_shane("قیمت فرش ۷۰۰ شانه"), 700)
        self.assertEqual(extract_shane("فرش ۱۲۰۰ شانه چنده"), 1200)
        self.assertEqual(extract_shane("هفتصد شانه"), 700)
        self.assertIsNone(extract_shane("سلام"))

    def test_extract_size(self) -> None:
        self.assertEqual(extract_size_m("فرش ۹ متری"), 9)
        self.assertEqual(extract_size_m("قیمت ۱۲ متری"), 12)
        self.assertEqual(extract_size_m("نه متری دارید؟"), 9)
        self.assertIsNone(extract_size_m("سلام"))

    def test_price_and_greeting_detection(self) -> None:
        self.assertTrue(is_price_question("قیمت این چنده؟"))
        self.assertTrue(is_price_question("چند می‌شه"))
        self.assertFalse(is_price_question("سلام خوبید"))
        self.assertTrue(is_greeting("سلام"))
        self.assertTrue(is_greeting("سلام وقت بخیر"))
        self.assertFalse(is_greeting("قیمت فرش چنده"))


class TestPricingEngine(TempConfigMixin):
    def setUp(self) -> None:
        super().setUp()
        self.engine = PricingEngine(self.config)
        self.session = Session(conversation_id="c1")

    def decide(self, text: str, msg_type: str = "TEXT"):
        return self.engine.decide(text, self.session, msg_type=msg_type)

    # ------------------------------------------------------------- محصولات
    def test_price_of_700_shane(self) -> None:
        decision = self.decide("قیمت فرش ۷۰۰ شانه چنده؟")
        self.assertEqual(decision.rule_id, RULE_PRODUCT)
        self.assertIsNotNone(decision.product)
        self.assertEqual(decision.product.id, "carpet-700-shane")
        # بازهٔ قیمت با رقم فارسی در متن پاسخ آمده باشد
        self.assertIn("۳٬۵۰۰٬۰۰۰", decision.text)
        self.assertIn("۶٬۵۰۰٬۰۰۰", decision.text)
        self.assertIn(self.config.settings.site_url, decision.text)

    def test_price_of_1200_shane(self) -> None:
        decision = self.decide("۱۲۰۰ شانه چند؟")
        self.assertEqual(decision.rule_id, RULE_PRODUCT)
        self.assertEqual(decision.product.id, "carpet-1200-shane")

    def test_price_of_9_meter(self) -> None:
        decision = self.decide("فرش ۹ متری قیمتش چنده؟")
        self.assertEqual(decision.rule_id, RULE_PRODUCT)
        self.assertEqual(decision.product.id, "carpet-9m")

    def test_discount_product(self) -> None:
        decision = self.decide("فرش فوق‌تخفیفی دارید؟")
        self.assertEqual(decision.rule_id, RULE_PRODUCT)
        self.assertEqual(decision.product.id, "carpet-discount")

    def test_generic_price_question_asks_for_model(self) -> None:
        decision = self.decide("قیمت فرش چنده؟")
        self.assertEqual(decision.rule_id, RULE_PRICE_PROMPT)
        self.assertEqual(decision.state, "AWAITING_PRICE_MODEL")
        self.assertTrue(decision.needs_buttons)

    # --------------------------------------------------------- سؤالات متداول
    def test_faq_shipping(self) -> None:
        decision = self.decide("هزینه ارسال به شیراز چقدره؟")
        self.assertEqual(decision.rule_id, RULE_FAQ)
        self.assertEqual(decision.faq_id, "shipping")

    def test_faq_payment(self) -> None:
        decision = self.decide("امکان پرداخت قسطی دارید؟")
        self.assertEqual(decision.rule_id, RULE_FAQ)
        self.assertEqual(decision.faq_id, "payment")

    # ------------------------------------------------------------- رفتارها
    def test_greeting_returns_menu(self) -> None:
        decision = self.decide("سلام وقت بخیر")
        self.assertEqual(decision.rule_id, RULE_GREETING)
        self.assertTrue(decision.needs_buttons)

    def test_out_of_scope_returns_site_link(self) -> None:
        decision = self.decide("شماره واتساپتون چنده؟")
        self.assertEqual(decision.rule_id, RULE_FALLBACK)
        self.assertIn(self.config.settings.site_url, decision.text)

    def test_handoff_to_human(self) -> None:
        decision = self.decide("لطفاً با کارشناس وصل کنید")
        self.assertEqual(decision.rule_id, RULE_HANDOFF)
        self.assertTrue(decision.handoff)

    def test_non_text_message(self) -> None:
        decision = self.decide("", msg_type="IMAGE")
        self.assertEqual(decision.rule_id, RULE_MEDIA)

    def test_buttons_are_well_formed(self) -> None:
        buttons = self.engine.build_menu_buttons()
        self.assertIn("rows", buttons)
        self.assertTrue(buttons["rows"])
        for row in buttons["rows"]:
            self.assertLessEqual(len(row["buttons"]), 3)
            for button in row["buttons"]:
                self.assertIn("caption", button)
                self.assertIn("action", button)

    def test_site_url_change_is_reflected(self) -> None:
        """قیمت‌ها و متن‌ها باید بدون تغییر کد قابل ویرایش باشند."""
        raw = self.config.raw_settings()
        raw["site_url"] = "https://example-shop.test"
        self.config.save_settings(raw)

        engine = PricingEngine(self.config)
        decision = engine.decide("محصول عجیب و غریب دارید؟", Session(conversation_id="c2"))
        self.assertIn("https://example-shop.test", decision.text)

    def test_price_change_is_reflected(self) -> None:
        """تغییر قیمت در فایل، باید فوراً در پاسخ ربات دیده شود."""
        catalog = self.config.raw_catalog()
        for product in catalog["products"]:
            if product["id"] == "carpet-700-shane":
                product["price_from"] = 1111111
                product["price_to"] = 2222222
        self.config.save_catalog(catalog)

        engine = PricingEngine(self.config)
        decision = engine.decide("قیمت ۷۰۰ شانه", Session(conversation_id="c3"))
        self.assertIn("۱٬۱۱۱٬۱۱۱", decision.text)
        self.assertIn("۲٬۲۲۲٬۲۲۲", decision.text)


if __name__ == "__main__":
    unittest.main()
