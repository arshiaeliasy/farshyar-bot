#!/usr/bin/env python3
"""کاوشگر دور دوم — حوزه‌هایی که آزمون‌های قبلی پوشش نمی‌دادند.

موارد بررسی‌شده:
  ۱. همزمانی: چند وبهوک هم‌زمان بدون خطا و بدون شمارش اشتباه
  ۲. نشتی حافظه در محدودکنندهٔ نرخ (اجرای ۲۴ ساعته)
  ۳. پیکربندی خراب‌شده توسط مدیر (آکولاد در متن، لینک خالی، عدد نامعتبر)
  ۴. محدودیت حجم بدنهٔ درخواست
  ۵. ساعت کاری خارج از وقت
  ۶. پاسخ به اولین سؤال مشتری در همان پیام اول

اجرا:
    python tools/stress.py
"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from farshyar_bot.bot import BotService, IncomingEvent, RateLimiter
from farshyar_bot.config import BotConfig, Secrets
from farshyar_bot.engine import PricingEngine
from farshyar_bot.storage import Session, Storage

problems: list[str] = []


def ok(label: str, cond: bool, detail: str = "") -> None:
    print(f"{'✅' if cond else '❌'} {label}" + (f" — {detail}" if detail else ""))
    if not cond:
        problems.append(label + (f": {detail}" if detail else ""))


class Sender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.lock = threading.Lock()

    def send_bot_message(self, conversation_id, text, *, buttons=None, msg_type="TEXT", **kw):
        with self.lock:
            self.sent.append((conversation_id, text))
        return {"conversation_id": conversation_id}


def tmp_config(name: str) -> BotConfig:
    """پیکربندی مستقل در پوشهٔ موقت، تا فایل‌های واقعی دست‌نخورده بمانند."""
    import shutil

    root = Path(__file__).resolve().parents[1] / ".test-tmp" / name
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(Path(__file__).resolve().parents[1] / "config", root / "config")
    return BotConfig(
        secrets=Secrets(webhook_auth_key="k", api_key="a", app_slug="s"),
        config_dir=root / "config",
    )


def ev(mid: str, text: str, conv: str = "c1", msg_type: str = "TEXT") -> IncomingEvent:
    return IncomingEvent(
        event_type="NEW_CHATBOT_MESSAGE",
        conversation_id=conv,
        thread_key="t",
        message_id=mid,
        text=text,
        msg_type=msg_type,
        sender_type="HUMAN",
    )


# ---------------------------------------------------------------- ۱) همزمانی
def test_concurrency() -> None:
    print("\n" + "=" * 70)
    print(" ۱) همزمانی — ۴۰ وبهوک هم‌زمان")
    print("=" * 70)
    config = tmp_config("stress-concurrency")
    db = Path(__file__).resolve().parents[1] / ".test-tmp" / "stress.sqlite3"
    if db.exists():
        db.unlink()
    storage = Storage(db)
    sender = Sender()
    bot = BotService(config, storage, sender)

    errors: list[str] = []
    # ۲۰ مکالمهٔ مختلف، هر کدام ۲ پیام
    def worker(idx: int) -> None:
        try:
            conv = f"conv-{idx % 20}"
            bot.handle_event(ev(f"m{idx}-a", "سلام", conv))
            bot.handle_event(ev(f"m{idx}-b", "قیمت فرش ۷۰۰ شانه", conv))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(40)]
    started = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    elapsed = time.time() - started

    ok("بدون استثنا در ۴۰ درخواست هم‌زمان", not errors, "; ".join(errors[:3]))
    summary = storage.summary()
    ok("۲۰ مکالمه ثبت شد", summary["conversations"] == 20, f"واقعی: {summary['conversations']}")
    # ۴۰ ریسه × ۲ رویداد = ۸۰ رویداد یکتا روی ۲۰ مکالمه
    ok("۸۰ پیام ورودی ثبت شد", summary["incoming_messages"] == 80, f"واقعی: {summary['incoming_messages']}")
    ok(
        "تعداد پاسخ‌ها در محدودهٔ منطقی است (خوشامدگویی + پاسخ هر پیام)",
        summary["outgoing_messages"] <= 160,
        f"پاسخ‌ها: {summary['outgoing_messages']}",
    )
    print(f"   زمان اجرا: {elapsed:.2f} ثانیه")


# ------------------------------------------------------- ۲) نشتی حافظه
def test_memory_growth() -> None:
    print("\n" + "=" * 70)
    print(" ۲) نشتی حافظه — محدودکنندهٔ نرخ در اجرای ۲۴ ساعته")
    print("=" * 70)
    limiter = RateLimiter(per_key_per_minute=6)
    # سناریوی واقعی ۲۴ ساعته: کاربران در طول زمان می‌آیند و می‌روند.
    # هر کاربر جدید ۳۰ ثانیه بعد از آخرین فعالیتش باید آزاد شود.
    start = 1000.0
    for i in range(20000):
        limiter.allow(f"user-{i}", now=start + i * 3.0)  # هر ۳ ثانیه یک کاربر جدید
    size = len(limiter._hits)
    ok(
        "حافظهٔ محدودکننده در سناریوی ۲۴ ساعته محدود می‌ماند",
        size <= 100,
        f"اندازهٔ دیکشنری: {size}",
    )

    # سقف سخت: ترافیک انفجاری (همه در یک ثانیه) هم نباید حافظه را پر کند.
    # حافظه در بازهٔ [max_keys, 1.25×max_keys] محدود می‌ماند (هیسترزیس، برای
    # اینکه پاک‌سازی در هر درج اجرا نشود).
    cap = 1000
    burst = RateLimiter(per_key_per_minute=6, max_keys=cap)
    for i in range(20000):
        burst.allow(f"burst-{i}", now=5000.0 + i * 0.0001)
    ok(
        "سقف سخت در ترافیک انفجاری اعمال می‌شود",
        len(burst._hits) <= int(cap * 1.25),
        f"اندازه: {len(burst._hits)} (سقف {cap})",
    )


# ---------------------------------------- ۳) پیکربندی خراب‌شده توسط مدیر
def test_broken_config() -> None:
    print("\n" + "=" * 70)
    print(" ۳) پیکربندی خراب توسط مدیر (آکولاد، لینک خالی)")
    print("=" * 70)
    config = tmp_config("stress-config")
    engine = PricingEngine(config)

    # آکولاد تنها در متن خوشامدگویی — مدیر ممکن است اشتباهی تایپ کند
    raw = config.raw_settings()
    raw["welcome_message"] = "سلام { این متن ناقص است"
    raw["fallback_message"] = "لطفاً به {site_url مراجعه کنید"
    raw["price_prompt"] = "مدل را بگویید }"
    config.save_settings(raw)

    for label, key in [("خوشامدگویی", "welcome"), ("خیم", None)]:
        pass

    try:
        text = config.settings.render("welcome_message")
        ok("متن خوشامدگویی با آکولاد ناقص، ربات را از کار نمی‌اندازد", isinstance(text, str), text[:40])
    except Exception as exc:  # noqa: BLE001
        ok("متن خوشامدگویی با آکولاد ناقص، ربات را از کار نمی‌اندازد", False, f"{type(exc).__name__}: {exc}")

    try:
        decision = engine.decide("سؤال نامربوط xyz", Session(conversation_id="x"))
        ok("متن fallback با آکولاد ناقص، خطا نمی‌دهد", isinstance(decision.text, str))
    except Exception as exc:  # noqa: BLE001
        ok("متن fallback با آکولاد ناقص، خطا نمی‌دهد", False, f"{type(exc).__name__}: {exc}")

    try:
        engine.decide("قیمت فرش چنده؟", Session(conversation_id="y"))
        ok("متن price_prompt با آکولاد بسته، خطا نمی‌دهد", True)
    except Exception as exc:  # noqa: BLE001
        ok("متن price_prompt با آکولاد بسته، خطا نمی‌دهد", False, f"{type(exc).__name__}: {exc}")

    # لینک سایت خالی
    raw = config.raw_settings()
    raw["site_url"] = ""
    config.save_settings(raw)
    decision = PricingEngine(config).decide("قیمت فرش ۷۰۰ شانه", Session(conversation_id="z"))
    ok("با لینک خالی، ربات خطا نمی‌دهد", isinstance(decision.text, str))

    # قالب قیمت ناقص (متغیر ناموجود)
    raw = config.raw_settings()
    raw["site_url"] = "https://x.test"
    raw["price_template"] = "قیمت {title}: {unknown_var}"
    config.save_settings(raw)
    decision = PricingEngine(config).decide("قیمت فرش ۷۰۰ شانه", Session(conversation_id="w"))
    ok("با متغیر ناشناخته در قالب، ربات خطا نمی‌دهد", isinstance(decision.text, str), decision.text[:40])


# ------------------------------------------- ۴) محدودیت حجم بدنهٔ درخواست
def test_body_size_limit() -> None:
    print("\n" + "=" * 70)
    print(" ۴) محدودیت حجم بدنهٔ درخواست")
    print("=" * 70)
    from farshyar_bot.server import build_server

    config = tmp_config("stress-body")
    storage = Storage(Path(__file__).resolve().parents[1] / ".test-tmp" / "body.sqlite3")
    bot = BotService(config, storage, Sender())
    server = build_server(config, storage, bot, "127.0.0.1", 0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        # بدنهٔ ۸ مگابایتی — نباید سرور را از پا دربیاورد
        big = b"{" + b'"x":"' + b"a" * (8 * 1024 * 1024) + b'"}'
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/webhook/kenar",
            data=big,
            headers={"Content-Type": "application/json", "Authorization": "k"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
        ok("درخواست ۸ مگابایتی رد می‌شود (نه کرش)", status in (400, 413), f"HTTP {status}")

        # سرور باید همچنان پاسخ‌گو باشد
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10) as resp:
            ok("سرور پس از درخواست بزرگ سالم است", resp.status == 200)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ------------------------------------------------------ ۵) ساعت کاری
def test_business_hours() -> None:
    print("\n" + "=" * 70)
    print(" ۵) ساعت کاری")
    print("=" * 70)
    config = tmp_config("stress-hours")
    raw = config.raw_settings()
    raw["business_hours"] = {"enabled": True, "start": "09:00", "end": "21:00", "weekdays_only": False}
    config.save_settings(raw)

    class S:
        def __init__(self):
            self.n = 0

        def send_bot_message(self, c, t, **k):
            self.n += 1
            return {}

    db = Path(__file__).resolve().parents[1] / ".test-tmp" / "hours.sqlite3"
    if db.exists():
        db.unlink()
    bot = BotService(config, Storage(db), S())

    # ساعت ۳ بامداد — خارج از وقت
    night = datetime(2026, 12, 10, 3, 0)
    from farshyar_bot.storage import TEHRAN_TZ

    storage = Storage(db)
    storage.touch_conversation("n1")
    session = storage.get_session("n1")
    session.welcome_sent = True
    storage.save_session(session)

    engine = PricingEngine(config)
    decision = engine.decide("قیمت فرش ۷۰۰ شانه", storage.get_session("n1"), now=night.replace(tzinfo=TEHRAN_TZ))
    ok("خارج از ساعت کاری، پیام مناسب ارسال می‌شود", decision.rule_id == "after_hours", decision.rule_id)

    # ساعت ۱۲ ظهر — داخل وقت
    noon = datetime(2026, 12, 10, 12, 0, tzinfo=TEHRAN_TZ)
    decision = engine.decide("قیمت فرش ۷۰۰ شانه", storage.get_session("n1"), now=noon)
    ok("داخل ساعت کاری، پاسخ قیمت داده می‌شود", decision.rule_id == "product", decision.rule_id)


# --------------------------------- ۶) پاسخ به اولین سؤال در پیام اول
def test_first_message_answered() -> None:
    print("\n" + "=" * 70)
    print(" ۶) اولین پیام مشتری — آیا سؤالش بی‌پاسخ می‌ماند؟")
    print("=" * 70)
    config = tmp_config("stress-first")
    db = Path(__file__).resolve().parents[1] / ".test-tmp" / "first.sqlite3"
    if db.exists():
        db.unlink()
    sender = Sender()
    bot = BotService(config, Storage(db), sender)

    result = bot.handle_event(ev("f1", "قیمت فرش ۷۰۰ شانه چنده؟", "first-1"))
    texts = [t for _, t in sender.sent]
    answered = any("۷۰۰ شانه" in t and "تومان" in t for t in texts)
    ok(
        "مشتری در همان پیام اول جواب سؤالش را می‌گیرد",
        answered,
        f"پیام‌های ارسالی: {len(texts)}",
    )
    print(f"   وضعیت: {result.status} | تعداد پیام ارسالی: {len(texts)}")

    # سلام تنها نباید پاسخ تکراری منو بدهد
    sender.sent.clear()
    bot.handle_event(ev("f2", "سلام", "first-2"))
    menus = sum(1 for _, t in sender.sent if "راهنمایی سریع" in t)
    ok("برای «سلام» فقط یک منو ارسال می‌شود", menus == 1, f"تعداد منو: {menus}")


def main() -> int:
    test_concurrency()
    test_memory_growth()
    test_broken_config()
    test_body_size_limit()
    test_business_hours()
    test_first_message_answered()

    print("\n" + "=" * 70)
    if problems:
        print(f"❌ {len(problems)} ایراد:")
        for p in problems:
            print(f"   • {p}")
    else:
        print("✅ هیچ ایرادی یافت نشد.")
    print("=" * 70)

    # پاک‌سازی
    import shutil

    shutil.rmtree(Path(__file__).resolve().parents[1] / ".test-tmp", ignore_errors=True)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())