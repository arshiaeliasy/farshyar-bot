"""هستهٔ ربات: پردازش رویداد ورودی دیوار و ارسال پاسخ خودکار.

جریان کار:
    رویداد وب‌هوک دیوار
        -> اعتبارسنجی امضای درخواست
        -> حذف پیام تکراری (idempotency)
        -> محدودیت نرخ پاسخ
        -> پیام خوشامدگویی (فقط یک‌بار در هر مکالمه)
        -> موتور قانون‌محور -> متن پاسخ
        -> ارسال با API رسمی کنار دیوار
        -> ثبت در دیتابیس
"""

from __future__ import annotations

import heapq
import hmac
import logging
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import BotConfig
from .engine import (
    Decision,
    PricingEngine,
    RULE_AFTER_HOURS,
    RULE_FAQ,
    RULE_FALLBACK,
    RULE_HANDOFF,
    RULE_MEDIA,
    RULE_PRICE_PROMPT,
    RULE_PRODUCT,
    RULE_RATE_LIMITED,
)
from .kenar import KenarAuthError, KenarError, KenarRateLimitError
from .storage import Storage

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60

#: قوانینی که «پاسخ به سؤال مشتری» محسوب می‌شوند. اگر مشتری در همان پیام اول
#: چنین سؤالی بپرسد، ربات علاوه بر خوشامدگویی، پاسخ را هم می‌فرستد.
SUBSTANTIVE_RULES = frozenset(
    {
        RULE_PRODUCT,
        RULE_FAQ,
        RULE_HANDOFF,
        RULE_PRICE_PROMPT,
        RULE_FALLBACK,
        RULE_MEDIA,
        RULE_AFTER_HOURS,
    }
)


@dataclass
class IncomingEvent:
    """رویداد استخراج‌شده از بدنهٔ وب‌هوک دیوار."""

    event_type: str
    conversation_id: str
    thread_key: str
    user_id: str | None = None
    peer_id: str | None = None
    post_token: str | None = None
    message_id: str | None = None
    text: str = ""
    msg_type: str = "TEXT"
    sender_type: str = "HUMAN"
    sender_side: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class HandlingResult:
    status: str
    detail: str = ""
    decision: Decision | None = None
    reply_sent: bool = False
    conversation_id: str | None = None
    rules: list[str] = field(default_factory=list)


class RateLimiter:
    """محدودکنندهٔ سرعت پاسخ در حافظه (پنجرهٔ لغزان ۶۰ ثانیه‌ای).

    برای اجرای ۲۴ ساعته، کلیدهای بی‌استفاده به‌صورت دوره‌ای پاک می‌شوند. بدون
    این پاک‌سازی، هر مشتری جدید یک کلید دائمی در حافظه باقی می‌گذاشت و مصرف
    حافظه در طول هفته بی‌مرز رشد می‌کرد.
    """

    MAX_KEYS = 5000

    def __init__(self, per_key_per_minute: int = 6, max_keys: int | None = None) -> None:
        self.per_key_per_minute = max(1, per_key_per_minute)
        self.max_keys = max_keys or self.MAX_KEYS
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._last_sweep = 0.0

    def _sweep(self, now: float) -> None:
        """حذف کلیدهای بی‌استفاده و اعمال سقف سخت روی حافظه."""
        # ۱) کلیدهایی که پنجره‌شان کاملاً منقضی شده است
        stale = [
            key
            for key, bucket in self._hits.items()
            if not bucket or now - bucket[-1] > WINDOW_SECONDS
        ]
        for key in stale:
            del self._hits[key]

        # ۲) سقف سخت: اگر باز هم بیش از حد بود، قدیمی‌ترین‌ها حذف می‌شوند.
        #    این حالت فقط در ترافیک بسیار سنگین رخ می‌دهد؛ اولویت با حفظ
        #    پایداری سرویس است، نه دقت کامل محدودیت نرخ برای کاربر قدیمی.
        overflow = len(self._hits) - self.max_keys
        if overflow > 0:
            # eviction دسته‌ای: کمی بیشتر از حد لازم حذف می‌شود تا پاک‌سازی
            # بعدی دیرتر لازم شود (جلوگیری از هزینهٔ مرتب‌سازی در هر درج).
            evict_count = min(overflow + self.max_keys // 10, len(self._hits))
            oldest = heapq.nsmallest(
                evict_count,
                self._hits,
                key=lambda k: self._hits[k][-1] if self._hits[k] else 0.0,
            )
            for key in oldest:
                del self._hits[key]

        self._last_sweep = now

    def allow(self, key: str, *, now: float | None = None) -> bool:
        now = now if now is not None else time.time()
        with self._lock:
            # پاک‌سازی دوره‌ای (هر ۶۰ ثانیه) یا در صورت عبور از سقف سخت.
            # آستانهٔ ۱.۲۵ برابر باعث می‌شود پاک‌سازی دُربار انجام نشود و هر
            # درج به یک مرتب‌سازی کامل تبدیل نشود.
            over_cap = len(self._hits) > int(self.max_keys * 1.25)
            if now - self._last_sweep > WINDOW_SECONDS or over_cap:
                self._sweep(now)
            bucket = self._hits[key]
            while bucket and now - bucket[0] > WINDOW_SECONDS:
                bucket.popleft()
            if len(bucket) >= self.per_key_per_minute:
                return False
            bucket.append(now)
            return True

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)


def parse_event(payload: dict[str, Any]) -> IncomingEvent | None:
    """تبدیل بدنهٔ وب‌هوک دیوار به یک رویداد قابل پردازش.

    از دو قالب پشتیبانی می‌کند:
    • ``NEW_CHATBOT_MESSAGE`` (چت‌بات برنامه) که پیام در کلید
      ``new_chatbot_message`` قرار دارد.
    • ``NEW_MESSAGE`` (چت عادی آگهی) که پیام در کلید ``new_message`` است.
    """
    if not isinstance(payload, dict):
        return None

    event_type = str(payload.get("type", "")).upper()
    message = payload.get("new_chatbot_message")
    if not isinstance(message, dict):
        message = payload.get("new_message")
    if not isinstance(message, dict):
        message = payload.get("message") if isinstance(payload.get("message"), dict) else None
    if not isinstance(message, dict):
        return None

    conversation = message.get("conversation") or {}
    conversation_id = str(conversation.get("id") or message.get("conversation_id") or "")
    post_token = conversation.get("post_token") or message.get("post_token")
    sender = message.get("sender") or {}

    # کلید موضوع برای ردیابی گفتگو (در چت عادی: توکن آگهی + کاربر)
    user_id = message.get("user_id") or payload.get("user_id")
    peer_id = message.get("peer_id") or payload.get("peer_id")
    thread_key = str(post_token or conversation_id or payload.get("post_token") or "global")

    msg_type = str(message.get("type") or "TEXT").upper()
    text = message.get("text") or message.get("text_message") or ""

    if not conversation_id:
        return None

    return IncomingEvent(
        event_type=event_type,
        conversation_id=conversation_id,
        thread_key=thread_key,
        user_id=str(user_id) if user_id else None,
        peer_id=str(peer_id) if peer_id else None,
        post_token=str(post_token) if post_token else None,
        message_id=str(message.get("id")) if message.get("id") else None,
        text=str(text),
        msg_type=msg_type,
        sender_type=str(sender.get("type") or "HUMAN").upper(),
        sender_side=str(sender.get("side")) if sender.get("side") else None,
        raw=payload,
    )


class BotService:
    """سرویس اصلی ربات (قابل استفاده هم در حالت واقعی و هم در تست/شبیه‌ساز)."""

    def __init__(
        self,
        config: BotConfig,
        storage: Storage,
        sender: Any,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        self.storage = storage
        self.sender = sender
        self.clock = clock
        self.engine = PricingEngine(config)
        rate_cfg = config.settings.get("rate_limit") or {}
        self.limiter = RateLimiter(int(rate_cfg.get("per_user_per_minute", 6) or 6))

    # ------------------------------------------------------------ اعتبارسنجی
    def verify_webhook_auth(self, provided: str | None) -> bool:
        """بررسی هدر Authorization درخواست دیوار با «کلید شناسایی» پنل."""
        expected = (self.config.secrets.webhook_auth_key or "").strip()
        if not expected:
            # اگر تنظیم نشده باشد، درخواست‌ها پذیرفته نمی‌شوند (امن‌تر از پذیرش بی‌قید).
            logger.warning("کلید شناسایی وب‌هوک تنظیم نشده است؛ درخواست رد شد.")
            return False
        if not provided:
            return False
        # مقایسهٔ زمان‌ثابت برای جلوگیری از حدس‌زدن کلید از روی اختلاف زمان پاسخ
        return hmac.compare_digest(provided.strip(), expected)

    # --------------------------------------------------------------- پردازش
    def handle_payload(self, payload: dict[str, Any]) -> HandlingResult:
        event = parse_event(payload)
        if event is None:
            return HandlingResult(status="ignored", detail="رویداد قابل تشخیص نبود.")
        return self.handle_event(event)

    def handle_event(self, event: IncomingEvent) -> HandlingResult:
        rules: list[str] = []

        # اگر مدیر فایل‌های پیکربندی را مستقیم تغییر داده باشد، همان لحظه
        # اعمال می‌شود (بررسی زمان تغییر فایل، بسیار کم‌هزینه).
        self.config.reload_if_changed()

        # فقط پیام‌های ارسالی از سمت انسان پردازش می‌شوند؛
        # پیام‌های خود ربات نباید باعث حلقهٔ پاسخ شوند.
        if event.sender_type == "BOT":
            return HandlingResult(
                status="ignored",
                detail="پیام ارسالی از ربات است.",
                conversation_id=event.conversation_id,
            )

        # ۱) جلوگیری از پردازش تکراری (دیوار ممکن است رویداد را دوباره بفرستد)
        if event.message_id and self.storage.already_processed(event.message_id):
            return HandlingResult(
                status="duplicate",
                detail="این پیام قبلاً پردازش شده است.",
                conversation_id=event.conversation_id,
            )

        # ۲) ثبت مکالمه و پیام ورودی
        is_new_conversation = self.storage.touch_conversation(
            event.conversation_id,
            thread_key=event.thread_key,
            user_id=event.user_id,
            post_token=event.post_token,
            meta={"event_type": event.event_type},
        )
        logged = self.storage.log_message(
            message_id=event.message_id,
            conversation_id=event.conversation_id,
            direction="in",
            sender_type=event.sender_type,
            sender_side=event.sender_side,
            msg_type=event.msg_type,
            text=event.text,
        )
        if not logged:
            return HandlingResult(
                status="duplicate",
                detail="پیام تکراری بود.",
                conversation_id=event.conversation_id,
            )
        self.storage.increment_message_count(event.conversation_id, is_reply=False)
        rules.append("in:logged")

        rate_cfg = self.config.settings.get("rate_limit") or {}
        max_replies = int(rate_cfg.get("max_replies_per_conversation", 40) or 40)
        conversation = self._conversation_row(event.conversation_id)
        if conversation and int(conversation.get("reply_count") or 0) >= max_replies:
            return HandlingResult(
                status="rate_limited",
                detail="سقف پاسخ در این مکالمه پر شده است.",
                conversation_id=event.conversation_id,
                rules=rules,
            )

        # ۳) محدودیت نرخ
        limiter_key = event.user_id or event.conversation_id
        if not self.limiter.allow(f"user:{limiter_key}", now=self.clock()):
            warning = "به‌دلیل ارسال پیام‌های پرشمار، پاسخ‌گویی با تأخیر انجام می‌شود."
            self._deliver(event, warning, rule_id=RULE_RATE_LIMITED, buttons=None)
            return HandlingResult(
                status="rate_limited",
                detail="محدودیت نرخ اعمال شد.",
                conversation_id=event.conversation_id,
                rules=rules + [RULE_RATE_LIMITED],
                reply_sent=True,
            )

        session = self.storage.get_session(event.conversation_id)

        # ۴) پیام خوشامدگویی (فقط یک‌بار برای هر مکالمه)
        if not session.welcome_sent:
            welcome = self.config.settings.render("welcome_message")
            welcome_sent = self._deliver(event, welcome, rule_id="welcome", buttons=None)
            session.welcome_sent = True
            self.storage.save_session(session)
            rules.append("reply:welcome" if welcome_sent else "reply:welcome_failed")
            self._persist_session_interest(session, event)

            # اگر مشتری در همان پیام اول سؤال مشخصی پرسیده باشد (مثلاً
            # «قیمت فرش ۷۰۰ شانه چنده؟»)، فقط فرستادن منو کافی نیست و او باید
            # دوباره سؤالش را بپرسد. در این حالت پاسخ سؤال هم ارسال می‌شود.
            first_decision = self.engine.decide(event.text, session, msg_type=event.msg_type)
            if first_decision.rule_id in SUBSTANTIVE_RULES:
                session.awaiting = first_decision.state
                if first_decision.product is not None:
                    self.storage.set_conversation_interest(
                        event.conversation_id,
                        product_id=first_decision.product.id,
                        product_title=first_decision.product.title,
                        shane=first_decision.product.shane,
                        size_m=first_decision.product.size_m,
                        snapshot=True,
                    )
                    session.last_product_id = first_decision.product.id
                if first_decision.faq_id and first_decision.faq_id not in session.seen_faqs:
                    session.seen_faqs.append(first_decision.faq_id)
                if first_decision.handoff:
                    self.storage.request_handoff(event.conversation_id)
                self.storage.save_session(session)
                answered = self._deliver(
                    event,
                    first_decision.text,
                    rule_id=first_decision.rule_id,
                    decision=first_decision,
                )
                rules.append(f"rule:{first_decision.rule_id}")
                rules.append("reply:first_answer" if answered else "reply:first_answer_failed")
                return HandlingResult(
                    status="welcome_and_handled" if answered else "reply_failed",
                    detail=f"خوشامدگویی + پاسخ {first_decision.rule_id}",
                    decision=first_decision,
                    conversation_id=event.conversation_id,
                    rules=rules,
                    reply_sent=bool(welcome_sent or answered),
                )

            # پیام خوشامدگویی همراه با منوی راهنما
            menu_sent = self._deliver(
                event,
                self.config.settings.render("menu_hint"),
                rule_id="menu",
                buttons=self.engine.build_menu_buttons(),
            )
            rules.append("reply:menu" if menu_sent else "reply:menu_failed")
            return HandlingResult(
                status="welcome_sent" if (welcome_sent and menu_sent) else "reply_failed",
                detail="پیام خوشامدگویی و منو ارسال شد."
                if (welcome_sent and menu_sent)
                else "ارسال پیام خوشامدگویی ناموفق بود.",
                conversation_id=event.conversation_id,
                rules=rules,
                reply_sent=bool(welcome_sent or menu_sent),
            )

        # ۵) تصمیم‌گیری قانون‌محور
        decision = self.engine.decide(event.text, session, msg_type=event.msg_type)
        rules.append(f"rule:{decision.rule_id}")

        # ۶) به‌روزرسانی وضعیت مکالمه و علاقه‌مندی مشتری
        if decision.product is not None:
            self.storage.set_conversation_interest(
                event.conversation_id,
                product_id=decision.product.id,
                product_title=decision.product.title,
                shane=decision.product.shane,
                size_m=decision.product.size_m,
                snapshot=True,
            )
            session.last_product_id = decision.product.id
            rules.append(f"interest:{decision.product.id}")

        if decision.faq_id:
            if decision.faq_id not in session.seen_faqs:
                session.seen_faqs.append(decision.faq_id)

        session.awaiting = decision.state
        if decision.handoff:
            self.storage.request_handoff(event.conversation_id)
            rules.append("handoff")
        self.storage.save_session(session)

        # ۷) ارسال پاسخ
        reply_sent = self._deliver(event, decision.text, rule_id=decision.rule_id, decision=decision)
        rules.append("reply:sent" if reply_sent else "reply:failed")

        return HandlingResult(
            status="handled" if reply_sent else "reply_failed",
            detail=decision.rule_id,
            decision=decision,
            reply_sent=reply_sent,
            conversation_id=event.conversation_id,
            rules=rules,
        )

    # --------------------------------------------------------------- کمکی‌ها
    def _conversation_row(self, conversation_id: str) -> dict[str, Any] | None:
        return self.storage.conversation(conversation_id)

    def _persist_session_interest(self, session, event: IncomingEvent) -> None:
        product, _, shane, size_m = self.engine.match_product(event.text)
        if product is not None:
            self.storage.set_conversation_interest(
                event.conversation_id,
                product_id=product.id,
                product_title=product.title,
                shane=product.shane,
                size_m=product.size_m,
                snapshot=True,
            )
        elif shane is not None or size_m is not None:
            self.storage.set_conversation_interest(
                event.conversation_id, shane=shane, size_m=size_m
            )

    def _prepare_text(self, text: str) -> str:
        """آماده‌سازی متن پیش از ارسال: حذف فاصله‌های اضافی و برش طولانی‌ها.

        پیام بلندتر از سقف تعیین‌شده بریده می‌شود، چون دیوار پیام‌های بسیار
        بلند را نمی‌پذیرد و برای مشتری هم ناخواناست.
        """
        if not text:
            return ""
        cleaned = str(text).strip()
        if not cleaned:
            return ""

        limit = self.config.settings.max_message_chars
        if len(cleaned) <= limit:
            return cleaned

        # برش در مرز واژه تا متن خراب نشود
        suffix = "\n…"
        cut = cleaned[: max(0, limit - len(suffix))]
        boundary = cut.rfind(" ")
        if boundary > limit * 0.6:
            cut = cut[:boundary]
        logger.info("متن پاسخ برای ارسال کوتاه شد (%d → %d نویسه).", len(cleaned), len(cut))
        return cut.rstrip() + suffix

    def _deliver(
        self,
        event: IncomingEvent,
        text: str,
        *,
        rule_id: str,
        decision: Decision | None = None,
        buttons: dict[str, Any] | None = None,
    ) -> bool:
        if buttons is None and decision is not None and decision.needs_buttons:
            buttons = self.engine.build_menu_buttons()

        # پیام خالی هرگز نباید ارسال شود: دیوار آن را رد می‌کند و بدترین حالت،
        # سکوت ربات در برابر مشتری است. اگر متن خالی بود، پیام ایمن می‌فرستیم.
        text = self._prepare_text(text)
        if not text:
            logger.error("متن پاسخ خالی بود (قانون: %s)؛ پیام ایمن جایگزین شد.", rule_id)
            text = self._prepare_text(self.config.settings.render("fallback_message"))

        if decision is not None and decision.delay_ms:
            time.sleep(decision.delay_ms / 1000.0)

        self.storage.touch_conversation(event.conversation_id)
        try:
            self.sender.send_bot_message(event.conversation_id, text, buttons=buttons)
        except KenarAuthError as exc:
            logger.error("خطای دسترسی هنگام ارسال پاسخ: %s", exc)
            self.storage.log_message(
                message_id=None,
                conversation_id=event.conversation_id,
                direction="out",
                msg_type="ERROR",
                text=f"خطای دسترسی: {exc}",
                rule_id=rule_id,
            )
            return False
        except KenarRateLimitError as exc:
            logger.warning("محدودیت نرخ دیوار: %s", exc)
            self.storage.log_message(
                message_id=None,
                conversation_id=event.conversation_id,
                direction="out",
                msg_type="ERROR",
                text=f"محدودیت نرخ درخواست: {exc}",
                rule_id=rule_id,
            )
            return False
        except KenarError as exc:
            logger.error("خطای ارسال پاسخ: %s", exc)
            self.storage.log_message(
                message_id=None,
                conversation_id=event.conversation_id,
                direction="out",
                msg_type="ERROR",
                text=f"خطای ارسال: {exc}",
                rule_id=rule_id,
            )
            return False

        self.storage.log_message(
            message_id=None,
            conversation_id=event.conversation_id,
            direction="out",
            sender_type="BOT",
            msg_type="TEXT",
            text=text,
            rule_id=rule_id,
        )
        self.storage.increment_message_count(event.conversation_id, is_reply=True)
        return True
