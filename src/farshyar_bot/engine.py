"""موتور قانون‌محور پاسخ‌گویی (بدون هوش مصنوعی).

روش کار، دقیقاً مطابق نیازمندی‌های پروژه:

۱. بررسی «ارجاع به کارشناس» بر اساس کلیدواژه
۲. تطبیق سؤالات متداول (کلمات و عبارات مشخص در پیام مشتری)
۳. تطبیق محصول از روی شانه و متراژ (قوانین و شرط‌های برنامه‌نویسی)
۴. اگر سؤال خارج از اطلاعات تعریف‌شده بود -> ارسال لینک سایت
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime

from .config import BotConfig, FaqItem, Product
from .normalizer import (
    extract_shane,
    extract_size_m,
    format_toman_fa,
    is_availability_question,
    is_greeting,
    is_price_question,
    keyword_hits,
    normalize,
)
from .storage import Session, TEHRAN_TZ

# شناسهٔ قوانین (برای ثبت در دیتابیس و گزارش‌گیری)
RULE_HANDOFF = "handoff"
RULE_FAQ = "faq"
RULE_PRODUCT = "product"
RULE_PRICE_PROMPT = "price_prompt"
RULE_GREETING = "greeting"
RULE_AFTER_HOURS = "after_hours"
RULE_MEDIA = "media_unsupported"
RULE_FALLBACK = "fallback"
RULE_RATE_LIMITED = "rate_limited"

FAQ_MIN_HITS = 1

# واژه‌هایی که نشان می‌دهند پرسش دربارهٔ خودِ کالا است. برای درخواست
# شفاف‌سازی قیمت لازم است، تا سؤال‌هایی مثل «شماره واتساپتون چنده؟» به‌اشتباه
# به‌عنوان استعلام قیمت فرش تفسیر نشوند.
PRODUCT_HINT_WORDS = [
    "فرش",
    "قالی",
    "قالیچه",
    "موکت",
    "کناره",
    "پادری",
    "تابلو فرش",
    "فرش ماشینی",
    "دستباف",
]


@dataclass
class Decision:
    """تصمیم موتور برای یک پیام ورودی."""

    text: str
    rule_id: str
    product: Product | None = None
    faq_id: str | None = None
    needs_buttons: bool = False
    handoff: bool = False
    state: str | None = None
    delay_ms: int = 0
    debug: dict[str, object] = field(default_factory=dict)


class PricingEngine:
    """تطبیق پیام مشتری با لیست قیمت و سؤالات متداول."""

    def __init__(self, config: BotConfig) -> None:
        self.config = config

    # ------------------------------------------------------------- helpers
    @property
    def settings(self):
        return self.config.settings

    def _delay(self) -> int:
        cfg = self.settings.get("reply_delay_ms") or {}
        low = int(cfg.get("min", 0) or 0)
        high = int(cfg.get("max", 0) or 0)
        if high <= low:
            return max(0, low)
        return random.randint(low, high)

    def match_product(self, text: str) -> tuple[Product | None, int, int | None, int | None]:
        """بهترین محصول منطبق با متن را پیدا می‌کند.

        خروجی: (محصول، امتیاز، شانه استخراج‌شده، متراژ استخراج‌شده)
        """
        scent_shane = extract_shane(text)
        scent_size = extract_size_m(text)

        best: Product | None = None
        best_score = 0

        for product in self.config.catalog.active_products():
            score = 0

            if product.shane is not None:
                if scent_shane == product.shane:
                    score += 300
                elif scent_shane is not None:
                    # شانه گفته‌شده ولی متفاوت است
                    score -= 50
            if product.size_m is not None:
                if scent_size == product.size_m:
                    score += 250
                elif scent_size is not None:
                    score -= 50

            alias_hits = keyword_hits(text, product.aliases)
            if alias_hits:
                score += 120 * alias_hits + 60

            if product.title:
                norm_title = normalize(product.title)
                if norm_title and norm_title in normalize(text):
                    score += 200

            if score <= 0:
                continue

            # اولویت به‌عنوان تیک‌بریکر
            score += int(product.priority) / 1000.0
            if score > best_score:
                best_score = score
                best = product

        return best, int(best_score), scent_shane, scent_size

    def match_faq(self, text: str) -> tuple[FaqItem | None, int]:
        best: FaqItem | None = None
        best_hits = 0
        for item in self.config.faq.items:
            hits = keyword_hits(text, item.keywords)
            if hits > best_hits:
                best_hits = hits
                best = item
        return best, best_hits

    def _format_response(self, template: str, **values: object) -> str:
        """جایگزینی امن متغیرها؛ اگر قالب ناقص بود، متن خراب نمی‌شود."""
        out = template or ""
        for key, value in values.items():
            out = out.replace("{" + key + "}", str(value))
        # متغیرهای سراسری
        out = out.replace("{site_url}", self.settings.site_url)
        out = out.replace("{shop_name}", self.settings.shop_name)
        out = out.replace("{phone}", str(self.settings.get("phone", "")))
        return out

    def build_menu_buttons(self) -> dict:
        """دکمه‌های منوی راهنما برای درج زیر پیام."""
        labels = self.settings.get("button_labels") or {}
        buttons = [
            {"caption": labels.get("carpet_700", "فرش ۷۰۰ شانه"), "keyword": "قیمت فرش ۷۰۰ شانه"},
            {"caption": labels.get("carpet_1200", "فرش ۱۲۰۰ شانه"), "keyword": "قیمت فرش ۱۲۰۰ شانه"},
            {"caption": labels.get("carpet_9m", "فرش ۹ متری"), "keyword": "قیمت فرش ۹ متری"},
            {"caption": labels.get("discount", "فرش‌های فوق‌تخفیفی"), "keyword": "فرش فوق‌تخفیفی"},
        ]
        site_caption = self.settings.get("site_button_caption", "مشاهده سایت")
        rows = [
            {
                "buttons": [
                    {
                        "action": {"open_server_link": {"data": {"keyword": b["keyword"]}}},
                        "caption": b["caption"],
                    }
                    for b in buttons[:2]
                ]
            },
            {
                "buttons": [
                    {
                        "action": {"open_server_link": {"data": {"keyword": b["keyword"]}}},
                        "caption": b["caption"],
                    }
                    for b in buttons[2:4]
                ]
            },
            {
                "buttons": [
                    {
                        "action": {"open_direct_link": self.settings.site_url},
                        "caption": site_caption,
                    }
                ]
            },
        ]
        return {"rows": rows}

    # ------------------------------------------------------------- decision
    def decide(
        self,
        text: str,
        session: Session,
        *,
        msg_type: str = "TEXT",
        now: datetime | None = None,
    ) -> Decision:
        """قانون اصلی تصمیم‌گیری برای یک پیام مشتری."""
        now = now or datetime.now(TEHRAN_TZ)
        settings = self.settings

        # ۰) پیام غیرمتنی (تصویر/فایل/صوت/موقعیت)
        if msg_type.upper() != "TEXT":
            return Decision(
                text=settings.render("unknown_media_message"),
                rule_id=RULE_MEDIA,
                state=session.awaiting,
            )

        norm = normalize(text)
        if not norm:
            return Decision(
                text=settings.render("fallback_message"),
                rule_id=RULE_FALLBACK,
                state=session.awaiting,
            )

        # ۱) خارج از ساعت کاری
        if not settings.business_hours_active(now.hour * 60 + now.minute):
            if session.welcome_sent:
                return Decision(
                    text=settings.render("after_hours_message"),
                    rule_id=RULE_AFTER_HOURS,
                    state=session.awaiting,
                    delay_ms=self._delay(),
                )

        # ۲) درخواست ارتباط با کارشناس
        handoff_cfg = settings.get("handoff") or {}
        handoff_keywords = [str(k) for k in handoff_cfg.get("keywords", [])]
        if handoff_keywords and keyword_hits(text, handoff_keywords):
            return Decision(
                text=settings.render("agent_handoff_message"),
                rule_id=RULE_HANDOFF,
                handoff=True,
                state=None,
                needs_buttons=False,
                delay_ms=self._delay(),
            )

        # ۳) خوشامدگویی بدون سؤال مشخص -> منوی راهنما
        #    این بررسی ارزان است و اول انجام می‌شود تا «سلام» وارد جست‌وجوی
        #    کلیدواژه‌ها نشود.
        if is_greeting(text):
            return Decision(
                text=settings.render("menu_hint"),
                rule_id=RULE_GREETING,
                needs_buttons=True,
                state=session.awaiting,
                delay_ms=self._delay(),
            )

        # ۴) تطبیق محصول (شانه / متراژ / کلیدواژهٔ محصول)
        product, score, shane, size_m = self.match_product(text)

        # ۵) سؤال متداول تعریف‌شده
        #    اولویت با سؤال متداول است، مگر اینکه مشتری محصول مشخصی را با
        #    امتیاز بالا خواسته باشد (مثلاً «قیمت فرش ۷۰۰ شانه») و یا مشخصه‌ای
        #    مثل شانه/متراژ صریحاً در پیام آمده باشد. مشخصهٔ صریح مهم‌تر از
        #    کلیدواژهٔ عمومی است، وگرنه «متراژ ۶ دارید؟» به سؤال متداول متراژ
        #    می‌چسبید و قیمت محصول اعلام نمی‌شد.
        faq, faq_hits = self.match_faq(text)
        explicit_attribute = shane is not None or size_m is not None
        if (
            faq is not None
            and faq_hits >= FAQ_MIN_HITS
            and (product is None or score < 300)
            and not explicit_attribute
        ):
            if not (faq.first_only and faq.id in session.seen_faqs):
                return Decision(
                    text=self._format_response(faq.response),
                    rule_id=RULE_FAQ,
                    faq_id=faq.id,
                    state=None,
                    delay_ms=self._delay(),
                    debug={"faq_hits": faq_hits, "faq_title": faq.title},
                )

        # ۶) تطبیق محصول -> اعلام بازهٔ قیمت + هدایت به سایت
        if product is not None:
            has_range = product.price_from != product.price_to
            template_key = "price_template" if has_range else "price_template_single"
            values = {
                "title": product.title,
                "price_from": self._toman(product.price_from),
                "price_to": self._toman(product.price_to),
                "note": product.note,
                "site_url": settings.site_url,
                "shop_name": settings.shop_name,
            }
            return Decision(
                text=self._format_response(str(settings.get(template_key, "")), **values),
                rule_id=RULE_PRODUCT,
                product=product,
                needs_buttons=True,
                state=None,
                delay_ms=self._delay(),
                debug={"score": score, "shane": shane, "size_m": size_m},
            )

        # ۷) سؤال قیمت دربارهٔ فرش، اما بدون ذکر مدل -> درخواست شفاف‌سازی
        #    اگر هیچ محصول فعالی تعریف نشده باشد، پرسیدن «کدام مدل؟» بن‌بست
        #    است؛ در آن حالت مشتری به سایت هدایت می‌شود.
        if is_price_question(text) and keyword_hits(text, PRODUCT_HINT_WORDS):
            if not self.config.catalog.active_products():
                return Decision(
                    text=settings.render("fallback_message"),
                    rule_id=RULE_FALLBACK,
                    needs_buttons=True,
                    state=None,
                    delay_ms=self._delay(),
                    debug={"reason": "no_active_products"},
                )
            return Decision(
                text=settings.render("price_prompt"),
                rule_id=RULE_PRICE_PROMPT,
                needs_buttons=True,
                state="AWAITING_PRICE_MODEL",
                delay_ms=self._delay(),
                debug={"matched_product": None},
            )

        # ۷) سؤال موجودی/عمومی -> لینک سایت
        if is_availability_question(text):
            return Decision(
                text=settings.render("fallback_message"),
                rule_id=RULE_FALLBACK,
                needs_buttons=True,
                state=None,
                delay_ms=self._delay(),
            )

        # ۸) خارج از اطلاعات تعریف‌شده -> لینک سایت
        return Decision(
            text=settings.render("fallback_message"),
            rule_id=RULE_FALLBACK,
            needs_buttons=True,
            state=None,
            delay_ms=self._delay(),
            debug={"matched_product": None},
        )

    @staticmethod
    def _toman(value: int) -> str:
        """قیمت را با رقم‌های فارسی و جداکننده هزارگان برمی‌گرداند."""
        return format_toman_fa(value)
