#!/usr/bin/env python3
"""کاوشگر دور سوم — اعتبارسنجی محتوای پیکربندی و محدودیت‌های ارسال.

موارد بررسی‌شده:
  ۱. کلیدهای حذف‌شده از تنظیمات (پنل) → ارسال پیام خالی به مشتری
  ۲. قیمت نامعتبر: معکوس، منفی، صفر
  ۳. محدودیت طول پیام دیوار
  ۴. شناسه‌های تکراری در محصولات و سؤالات متداول
  ۵. کاتالوگ خالی
  ۶. فرار HTML در پنل (XSS از روی شناسهٔ مکالمه)
  ۷. طول متن در دیتابیس و پیام‌های بسیار بلند

اجرا:
    python tools/config_audit.py
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from farshyar_bot.config import BotConfig, Secrets  # noqa: E402
from farshyar_bot.engine import PricingEngine  # noqa: E402
from farshyar_bot.storage import Session, Storage  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SANDBOX = ROOT / ".test-tmp" / "audit"
problems: list[str] = []

#: سقف منطقی طول پیام چت. دیوار پیام‌های بسیار بلند را نمی‌پذیرد و حتی اگر
#: بپذیرد، برای مشتری ناخواناست.
MAX_MESSAGE_CHARS = 2000


def ok(label: str, cond: bool, detail: str = "") -> None:
    print(f"{'✅' if cond else '❌'} {label}" + (f" — {detail}" if detail else ""))
    if not cond:
        problems.append(label + (f": {detail}" if detail else ""))


def fresh_config(name: str) -> BotConfig:
    target = SANDBOX / name
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ROOT / "config", target / "config")
    return BotConfig(secrets=Secrets(), config_dir=target / "config")


def main() -> int:
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX, ignore_errors=True)

    # ------------------------------------------------- ۱) کلیدهای حذف‌شده
    print("=" * 70)
    print(" ۱) کلید حذف‌شده از تنظیمات → نباید پیام خالی فرستاده شود")
    print("=" * 70)
    cfg = fresh_config("missing-keys")
    probes = [
        ("price_template", "قیمت فرش ۷۰۰ شانه"),
        ("price_template_single", "قیمت فرش ۷۰۰ شانه"),
        ("fallback_message", "سؤال نامربوط xyz"),
        ("welcome_message", "سلام"),
        ("menu_hint", "سلام"),
        ("price_prompt", "قیمت فرش چنده؟"),
        ("agent_handoff_message", "با کارشناس وصل کنید"),
        ("unknown_media_message", "x"),
        ("after_hours_message", "x"),
    ]
    for key, message in probes:
        raw = cfg.raw_settings()
        if key in raw:
            del raw[key]
            cfg.save_settings(raw)
        engine = PricingEngine(cfg)
        decision = engine.decide(message, Session(conversation_id="c"))
        text = decision.text
        ok(
            f"حذف «{key}» → پاسخ غیرخالی",
            bool(text and text.strip()),
            f"طول: {len(text)}",
        )
        # بازگردانی برای آزمون بعدی
        raw = cfg.raw_settings()
        defaults = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
        if key in defaults:
            raw[key] = defaults[key]
            cfg.save_settings(raw)

    # رندر مستقیم کلیدهای حذف‌شده
    raw = cfg.raw_settings()
    for key in ("welcome_message", "fallback_message", "menu_hint"):
        raw.pop(key, None)
    cfg.save_settings(raw)
    for key in ("welcome_message", "fallback_message", "menu_hint"):
        rendered = cfg.settings.render(key)
        ok(f"رندر «{key}» پس از حذف، متن پیش‌فرض می‌دهد", bool(rendered.strip()), repr(rendered[:40]))

    # --------------------------------------------- ۲) قیمت نامعتبر
    print("\n" + "=" * 70)
    print(" ۲) قیمت نامعتبر: معکوس، منفی، صفر")
    print("=" * 70)

    for label, frm, to, expect_valid in [
        ("قیمت معکوس (باید اصلاح شود)", 9_000_000, 1_000_000, True),
        ("قیمت منفی (باید غیرفعال شود)", -500_000, 1_000_000, False),
        ("قیمت صفر (باید غیرفعال شود)", 0, 0, False),
        ("قیمت نرمال", 3_500_000, 6_500_000, True),
        ("تک‌قیمت", 5_000_000, 5_000_000, True),
    ]:
        cfg2 = fresh_config(f"price-{abs(hash(label)) % 10000}")
        cat = cfg2.raw_catalog()
        for p in cat["products"]:
            if p["id"] == "carpet-700-shane":
                p["price_from"] = frm
                p["price_to"] = to
        cfg2.save_catalog(cat)

        product = next(p for p in cfg2.catalog.products if p.id == "carpet-700-shane")
        has_valid = product.price_from > 0 and product.price_to >= product.price_from
        ok(f"{label}: تشخیص درست اعتبار", has_valid == expect_valid, f"from={product.price_from} to={product.price_to}")

        decision = PricingEngine(cfg2).decide("قیمت فرش ۷۰۰ شانه", Session(conversation_id="p"))
        ok(f"{label}: پاسخ غیرخالی", bool(decision.text.strip()), f"طول: {len(decision.text)}")

    # --------------------------------------------- ۳) طول پیام
    print("\n" + "=" * 70)
    print(" ۳) محدودیت طول پیام (آنچه واقعاً به دیوار ارسال می‌شود)")
    print("=" * 70)

    from farshyar_bot.bot import BotService, IncomingEvent
    from farshyar_bot.storage import Session as _Session  # noqa: F401

    class Recorder:
        def __init__(self) -> None:
            self.texts: list[str] = []

        def send_bot_message(self, conversation_id, text, *, buttons=None, msg_type="TEXT", **kw):
            self.texts.append(text)
            return {"conversation_id": conversation_id}

    def delivered_text(cfg: BotConfig, text: str, conv: str) -> list[str]:
        """متن‌هایی که واقعاً برای ارسال به دیوار آماده می‌شوند."""
        db = cfg.config_dir.parent / "audit.sqlite3"
        if db.exists():
            db.unlink()
        recorder = Recorder()
        bot = BotService(cfg, Storage(db), recorder)
        bot.handle_event(
            IncomingEvent(
                event_type="NEW_CHATBOT_MESSAGE",
                conversation_id=conv,
                thread_key="t",
                message_id="m1",
                text="سلام",  # پیام اول تا خوشامدگویی رد شود
                msg_type="TEXT",
                sender_type="HUMAN",
            )
        )
        recorder.texts.clear()
        bot.handle_event(
            IncomingEvent(
                event_type="NEW_CHATBOT_MESSAGE",
                conversation_id=conv,
                thread_key="t",
                message_id="m2",
                text=text,
                msg_type="TEXT",
                sender_type="HUMAN",
            )
        )
        return recorder.texts

    cfg3 = fresh_config("long-message")
    cat = cfg3.raw_catalog()
    for p in cat["products"]:
        if p["id"] == "carpet-700-shane":
            p["note"] = "توضیح بسیار طولانی. " * 800  # ~۱۸٬۰۰۰ نویسه
    cfg3.save_catalog(cat)
    texts = delivered_text(cfg3, "قیمت فرش ۷۰۰ شانه", "lm")
    longest = max((len(t) for t in texts), default=0)
    ok(
        "توضیح بسیار بلند، به پیام قابل‌ارسال کوتاه می‌شود",
        texts and longest <= MAX_MESSAGE_CHARS,
        f"بلندترین پیام ارسالی: {longest} نویسه",
    )

    cfg4 = fresh_config("long-title")
    cat = cfg4.raw_catalog()
    for p in cat["products"]:
        if p["id"] == "carpet-700-shane":
            p["title"] = "عنوان " * 2000
    cfg4.save_catalog(cat)
    texts = delivered_text(cfg4, "قیمت فرش ۷۰۰ شانه", "lt")
    longest = max((len(t) for t in texts), default=0)
    ok(
        "عنوان بسیار بلند، به پیام قابل‌ارسال کوتاه می‌شود",
        texts and longest <= MAX_MESSAGE_CHARS,
        f"بلندترین پیام ارسالی: {longest} نویسه",
    )

    # پیام خالی هرگز نباید ارسال شود — حتی با تنظیمات خرابِ کامل
    cfg_empty = fresh_config("all-empty")
    cfg_empty.save_settings({})
    texts = delivered_text(cfg_empty, "سلام", "ae")
    ok(
        "با تنظیمات خالی، هیچ پیام خالی ارسال نمی‌شود",
        bool(texts) and all(t.strip() for t in texts),
        f"پیام‌ها: {[len(t) for t in texts]}",
    )

    # ------------------------------- ۴) شناسه‌های تکراری
    print("\n" + "=" * 70)
    print(" ۴) شناسه‌های تکراری در محصولات")
    print("=" * 70)
    cfg5 = fresh_config("dup-ids")
    cat = cfg5.raw_catalog()
    cat["products"].append(dict(cat["products"][0]))  # تکرار شناسه
    cfg5.save_catalog(cat)
    ids = [p.id for p in cfg5.catalog.products]
    ok("شناسه‌های تکراری تشخیص داده می‌شوند", len(ids) != len(set(ids)), f"{len(ids)} محصول، {len(set(ids))} شناسه یکتا")
    decision = PricingEngine(cfg5).decide("قیمت فرش ۷۰۰ شانه", Session(conversation_id="d"))
    ok("با شناسهٔ تکراری، ربات خطا نمی‌دهد", bool(decision.text.strip()))

    # --------------------------------------------- ۵) کاتالوگ خالی
    print("\n" + "=" * 70)
    print(" ۵) کاتالوگ خالی / بدون محصول فعال")
    print("=" * 70)
    cfg6 = fresh_config("empty-catalog")
    cfg6.save_catalog({"products": []})
    ok("کاتالوگ خالی بارگذاری می‌شود", cfg6.catalog.products == [])
    decision = PricingEngine(cfg6).decide("قیمت فرش ۷۰۰ شانه", Session(conversation_id="e"))
    ok("با کاتالوگ خالی، پاسخ به لینک سایت هدایت می‌شود", bool(decision.text.strip()) and "http" in decision.text, decision.rule_id)

    # همه غیرفعال
    cfg7 = fresh_config("inactive")
    cat = cfg7.raw_catalog()
    for p in cat["products"]:
        p["active"] = False
    cfg7.save_catalog(cat)
    ok("همهٔ محصولات غیرفعال، لیست فعال خالی است", cfg7.catalog.active_products() == [])
    decision = PricingEngine(cfg7).decide("قیمت فرش ۷۰۰ شانه", Session(conversation_id="i"))
    ok("با همهٔ محصولات غیرفعال، پاسخ غیرخالی است", bool(decision.text.strip()))

    # --------------------------------------------- ۶) فرار HTML
    print("\n" + "=" * 70)
    print(" ۶) فرار HTML در پنل مدیریت (XSS)")
    print("=" * 70)
    from farshyar_bot.server import _esc

    dangerous = '<script>alert(1)</script>" onmouseover="x'
    escaped = _esc(dangerous)
    ok("نویسه‌های خطرناک فرار داده می‌شوند", "<script>" not in escaped, escaped[:60])
    ok("گیومه فرار داده می‌شود (خروج از attribute)", "&quot;" in escaped or '"' not in escaped, escaped[:60])

    # --------------------------------------------- ۷) ذخیره‌سازی
    print("\n" + "=" * 70)
    print(" ۷) ذخیره‌سازی: متن‌های بلند و نویسه‌های خاص")
    print("=" * 70)
    db = SANDBOX / "storage.sqlite3"
    if db.exists():
        db.unlink()
    store = Storage(db)
    long_text = "س" * 50000
    special = "خط\nجدید\ttab\u200cنیم‌فاصله\U0001F600ایموجی"
    ok("ثبت متن ۵۰٬۰۰۰ نویسه‌ای", store.log_message(message_id="L1", conversation_id="c", direction="in", text=long_text))
    ok("ثبت نویسه‌های خاص", store.log_message(message_id="S1", conversation_id="c", direction="in", text=special))
    msgs = store.conversation_messages("c")
    ok("بازخوانی نویسه‌های خاص بدون تغییر", any(m["text"] == special for m in msgs))

    # پاک‌سازی
    print("\n" + "=" * 70)
    if problems:
        print(f"❌ {len(problems)} ایراد:")
        for p in problems:
            print(f"   • {p}")
    else:
        print("✅ هیچ ایرادی یافت نشد.")
    print("=" * 70)

    shutil.rmtree(SANDBOX, ignore_errors=True)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())