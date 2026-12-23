"""آزمون‌های بازگشتی برای باگ‌هایی که در مرحلهٔ دیباگ پیدا و رفع شدند.

هر آزمون این فایل، یک باگ واقعیِ پیداشده را قفل می‌کند تا در آینده برنگردد.
"""

from __future__ import annotations

import unittest

from base import TempConfigMixin
from farshyar_bot.engine import RULE_PRODUCT, PricingEngine
from farshyar_bot.normalizer import extract_shane, extract_size_m, keyword_hits
from farshyar_bot.storage import Session, Storage


class TestNumericBoundaryRegressions(unittest.TestCase):
    """باگ: کلیدواژهٔ «۷۰۰» داخل «۷۰۰۰» پیدا می‌شد و قیمت اشتباه اعلام می‌شد.

    این خطرناک‌ترین خطای یک ربات فروش است: اعلام قیمت نادرست به مشتری.
    """

    def test_keyword_hits_rejects_longer_number(self) -> None:
        self.assertEqual(keyword_hits("قیمت ۷۰۰۰ تومان", ["۷۰۰"]), 0)
        self.assertEqual(keyword_hits("کد ۷۰۰۱۲۳", ["۷۰۰"]), 0)
        self.assertEqual(keyword_hits("شماره ۱۷۰۰", ["۷۰۰"]), 0)
        self.assertEqual(keyword_hits("قیمت ۷۰۰ تومان", ["۷۰۰"]), 1)

    def test_keyword_hits_rejects_phrase_inside_longer_number(self) -> None:
        self.assertEqual(keyword_hits("قیمت فرش ۷۰۰۰ تومان", ["فرش ۷۰۰"]), 0)
        self.assertEqual(keyword_hits("قیمت فرش ۷۰۰ تومان", ["فرش ۷۰۰"]), 1)
        # «۹ متری» نباید داخل «۹۰ متری» پیدا شود
        self.assertEqual(keyword_hits("فرش ۹۰ متری", ["۹ متری"]), 0)
        self.assertEqual(keyword_hits("فرش ۹ متری", ["۹ متری"]), 1)

    def test_non_numeric_keyword_still_substring_matched(self) -> None:
        # فاصله‌گذاری آزاد فارسی باید همچنان تحمل شود
        self.assertEqual(keyword_hits("فرشفروشی داریم", ["فرش"]), 1)
        self.assertEqual(keyword_hits("تخفیفدار", ["تخفیف"]), 1)


class TestShaneOrderRegressions(unittest.TestCase):
    """باگ: «شانه ۷۰۰» (ترتیب برعکس) استخراج نمی‌شد."""

    def test_shane_before_number(self) -> None:
        self.assertEqual(extract_shane("قیمت شانه ۷۰۰"), 700)
        self.assertEqual(extract_shane("شانه ۱۲۰۰ دارید؟"), 1200)

    def test_shane_after_number(self) -> None:
        self.assertEqual(extract_shane("قیمت ۷۰۰ شانه"), 700)
        self.assertEqual(extract_shane("۱۲۰۰شانه"), 1200)

    def test_shane_out_of_range_is_ignored(self) -> None:
        # نباید عدد بزرگی مثل کد پیگیری را شانه فرض کند
        self.assertIsNone(extract_shane("کد پیگیری ۷۰۰۱۲۳ است"))


class TestSizeLabelRegressions(unittest.TestCase):
    """باگ: «متراژ ۶» و «ابعاد ۹» استخراج نمی‌شد."""

    def test_size_after_label(self) -> None:
        self.assertEqual(extract_size_m("متراژ ۶ دارید؟"), 6)
        self.assertEqual(extract_size_m("ابعاد ۱۲ چنده"), 12)
        self.assertEqual(extract_size_m("سایز ۹"), 9)

    def test_size_normal_forms(self) -> None:
        self.assertEqual(extract_size_m("۹ متری"), 9)
        self.assertEqual(extract_size_m("۱۲متری"), 12)
        self.assertEqual(extract_size_m("نه متری"), 9)


class TestExplicitAttributeBeatsFaq(TempConfigMixin):
    """باگ: «متراژ ۶ دارید؟» به‌جای قیمت محصول، به سؤال متداول «متراژها» می‌چسبید.

    مشخصهٔ صریح (شانه/متراژ) باید بر کلیدواژهٔ عمومی سؤال متداول اولویت داشته
    باشد، در غیر این صورت مشتری هیچ‌وقت قیمت نمی‌گیرد.
    """

    def setUp(self) -> None:
        super().setUp()
        self.engine = PricingEngine(self.config)

    def test_size_label_returns_product(self) -> None:
        decision = self.engine.decide("متراژ ۶ دارید؟", Session(conversation_id="t"))
        self.assertEqual(decision.rule_id, RULE_PRODUCT)
        self.assertEqual(decision.product.id, "carpet-6m")

    def test_size_after_ابعاد_returns_product(self) -> None:
        decision = self.engine.decide("ابعاد ۱۲ چنده", Session(conversation_id="t"))
        self.assertEqual(decision.rule_id, RULE_PRODUCT)
        self.assertEqual(decision.product.id, "carpet-12m")

    def test_generic_size_faq_still_works_without_number(self) -> None:
        # بدون عدد مشخص، سؤال متداول متراژ باید پاسخ دهد
        decision = self.engine.decide("چه متراژهایی دارید؟", Session(conversation_id="t"))
        self.assertEqual(decision.faq_id, "sizes")


class TestNoWrongPriceAnnouncement(TempConfigMixin):
    """گروه آزمون: ربات تحت هیچ شرایطی نباید قیمت اشتباه اعلام کند."""

    def setUp(self) -> None:
        super().setUp()
        self.engine = PricingEngine(self.config)

    def assert_no_product(self, text: str) -> None:
        decision = self.engine.decide(text, Session(conversation_id="n"))
        self.assertIsNone(
            decision.product,
            f"«{text}» نباید محصولی انتخاب کند ولی «{decision.product.title if decision.product else ''}» داد",
        )

    def test_unlisted_shane_does_not_get_wrong_price(self) -> None:
        for text in [
            "قیمت فرش ۹۰۰ شانه چنده؟",
            "قیمت فرش ۲۰۰۰ شانه",
            "قیمت فرش ۵۰۰۰ شانه",
            "فرش ۱۵۰۰ شانه دارید؟",
        ]:
            self.assert_no_product(text)

    def test_numbers_in_other_contexts(self) -> None:
        for text in [
            "کد پیگیری من ۷۰۰۱۲۳ است",
            "شماره‌ام ۰۹۱۲۳۴۵۶۷۸۹ است",
            "قیمت پژو ۲۰۶ چنده؟",
            "قیمت فرش ۷۰۰۰ تومان",
            "سال ۱۴۰۳ تولید شده؟",
        ]:
            self.assert_no_product(text)

    def test_valid_queries_still_work(self) -> None:
        """اطمینان از اینکه سخت‌گیری بیش از حد، تطبیق درست را از بین نبرد."""
        for text, expected in [
            ("قیمت فرش ۷۰۰ شانه", "carpet-700-shane"),
            ("قیمت فرش ۱۲۰۰ شانه", "carpet-1200-shane"),
            ("قیمت فرش ۵۰۰ شانه", "carpet-500-shane"),
            ("قیمت فرش ۱۰۰۰ شانه", "carpet-1000-shane"),
            ("قیمت فرش ۹ متری", "carpet-9m"),
            ("قیمت فرش ۶ متری", "carpet-6m"),
            ("قیمت فرش ۱۲ متری", "carpet-12m"),
            ("حراجی دارید؟", "carpet-discount"),
            ("قیمت کناره", "carpet-konareh"),
        ]:
            decision = self.engine.decide(text, Session(conversation_id="v"))
            self.assertIsNotNone(decision.product, f"«{text}» باید محصول بدهد")
            self.assertEqual(decision.product.id, expected, f"«{text}»")


class TestInterestSnapshot(TempConfigMixin):
    """باگ: در مکالمه‌ای که مشتری چند محصول می‌پرسید، «شانه» و «متراژ» محصولات
    قبلی با محصول آخر مخلوط می‌شد و گزارش تحلیلی گمراه‌کننده بود."""

    def test_interest_is_a_consistent_snapshot(self) -> None:
        from farshyar_bot.bot import BotService, IncomingEvent

        storage = Storage(self.temp_path("interest.sqlite3"))

        class Sender:
            def send_bot_message(self, *a, **k):
                return {}

        bot = BotService(self.config, storage, Sender())

        def event(mid: str, text: str) -> IncomingEvent:
            return IncomingEvent(
                event_type="NEW_CHATBOT_MESSAGE",
                conversation_id="conv-x",
                thread_key="t",
                message_id=mid,
                text=text,
                msg_type="TEXT",
                sender_type="HUMAN",
            )

        bot.handle_event(event("s0", "سلام"))
        bot.handle_event(event("s1", "قیمت ۷۰۰ شانه"))
        row = storage.conversation("conv-x")
        self.assertEqual(row["interested_shane"], 700)
        self.assertIsNone(row["interested_size_m"], "متراژ نباید مقدار قبلی داشته باشد")

        bot.handle_event(event("s2", "قیمت فرش ۹ متری"))
        row = storage.conversation("conv-x")
        self.assertEqual(row["interested_size_m"], 9)
        self.assertIsNone(row["interested_shane"], "شانهٔ محصول قبلی نباید باقی بماند")
        self.assertEqual(row["interested_product"], "فرش ۹ متری")

        # محصول بدون شانه و متراژ: هر دو باید پاک شوند
        bot.handle_event(event("s3", "فرش فوق‌تخفیفی دارید؟"))
        row = storage.conversation("conv-x")
        self.assertEqual(row["interested_product"], "فرش‌های فوق‌تخفیفی")
        self.assertIsNone(row["interested_shane"])
        self.assertIsNone(row["interested_size_m"])


if __name__ == "__main__":
    unittest.main()
