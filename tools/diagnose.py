#!/usr/bin/env python3
"""کاوشگر باگ — آزمون لبه‌ها روی کل سامانه.

این ابزار برای مرحلهٔ دیباگ نوشته شده و مواردی را می‌آزماید که در تست‌های
عادی ممکن است پوشش داده نشوند: نگارش‌های غیرمنتظرهٔ مشتری، ورودی‌های خراب،
و رفتار در شرایط خطا.

اجرا:
    python tools/diagnose.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from farshyar_bot.config import BotConfig  # noqa: E402
from farshyar_bot.engine import PricingEngine  # noqa: E402
from farshyar_bot.normalizer import (  # noqa: E402
    extract_shane,
    extract_size_m,
    is_greeting,
    is_price_question,
    normalize,
    word_in,
)
from farshyar_bot.storage import Storage, Session  # noqa: E402

findings: list[tuple[str, str, str]] = []


def check(label: str, got, expected, note: str = "") -> None:
    ok = got == expected
    mark = "✅" if ok else "❌"
    print(f"{mark} {label}\n     انتظار: {expected!r} | نتیجه: {got!r}")
    if not ok:
        findings.append((label, repr(expected), repr(got) + (f"  [{note}]" if note else "")))


def main() -> int:
    config = BotConfig()
    engine = PricingEngine(config)

    print("=" * 70)
    print(" ۱) استخراج شانه — نگارش‌های مختلف")
    print("=" * 70)
    check("۷۰۰ شانه", extract_shane("قیمت ۷۰۰ شانه"), 700)
    check("شانه ۷۰۰ (ترتیب برعکس)", extract_shane("قیمت شانه ۷۰۰"), 700)
    check("هفتصد شانه", extract_shane("قیمت هفتصد شانه"), 700)
    check("۹۰۰ شانه شیشه‌ای", extract_shane("۹۰۰ شانه شیشه ای"), 900)
    check("۱۲۰۰شانه بدون فاصله", extract_shane("۱۲۰۰شانه"), 1200)
    check("شانه‌ای ۸۰۰", extract_shane("شانه‌ای ۸۰۰"), 800)
    check("بدون شانه", extract_shane("فرش دارید؟"), None)

    print("\n" + "=" * 70)
    print(" ۲) استخراج متراژ — نگارش‌های مختلف")
    print("=" * 70)
    check("۹ متری", extract_size_m("فرش ۹ متری"), 9)
    check("نه متری", extract_size_m("نه متری دارید؟"), 9)
    check("۱۲متری بدون فاصله", extract_size_m("۱۲متری"), 12)
    check("متراژ ۶", extract_size_m("متراژ ۶"), 6)
    check("ابعاد ۹", extract_size_m("ابعاد ۹"), 9)
    check("بدون متراژ", extract_size_m("فرش دارید؟"), None)

    print("\n" + "=" * 70)
    print(" ۳) نرمال‌سازی — ورودی‌های عجیب")
    print("=" * 70)
    check("خالی", normalize(""), "")
    check("فقط فاصله", normalize("   "), "")
    check("نیم‌فاصله", normalize("فوق‌تخفیفی"), "فوق تخفیفی")
    check("کشیده", normalize("فرشـــیار"), "فرشیار")
    check("کاراکتر کنترلی RTL", normalize("\u200fسلام\u200e"), "سلام")
    check("متن طولانی", normalize("سلام" * 500)[:4], "سلام")
    check("نویسهٔ ترکیبی", normalize("ﻣﺘﻦ"), "متن")
    check("ضمه و اعراب", normalize("قِیمَت"), "قیمت")

    print("\n" + "=" * 70)
    print(" ۴) word_in — مرز واژه")
    print("=" * 70)
    check("واژه مستقل", word_in("قیمت 700 شانه", "700"), True)
    check("جزئی از عدد بزرگ‌تر", word_in("قیمت 7000", "700"), False)
    check("واژه در ابتدا", word_in("فرش ۹ متری", "فرش"), True)
    check("واژه در انتها", word_in("قیمت فرش", "فرش"), True)
    check("واژهٔ ناموجود", word_in("سلام", "فرش"), False)

    print("\n" + "=" * 70)
    print(" ۵) موتور — تطبیق محصول با نگارش‌های مختلف")
    print("=" * 70)

    cases = [
        ("قیمت فرش ۷۰۰ شانه چنده؟", "carpet-700-shane"),
        ("قیمت شانه ۷۰۰", "carpet-700-shane"),
        ("700 shane", "carpet-700-shane"),
        ("هفتصد شانه چند", "carpet-700-shane"),
        ("۱۲۰۰شانه", "carpet-1200-shane"),
        ("فرش ۱۲متری", "carpet-12m"),
        ("قیمت فرش ۹ متری", "carpet-9m"),
        ("فوق تخفیفی ها چنده", "carpet-discount"),
        ("حراجی دارید؟", "carpet-discount"),
        ("فرش پانصد شانه", "carpet-500-shane"),
    ]
    for text, expected_id in cases:
        decision = engine.decide(text, Session(conversation_id="p"))
        got = decision.product.id if decision.product else f"({decision.rule_id})"
        check(f"«{text}»", got, expected_id)

    print("\n" + "=" * 70)
    print(" ۶) موتور — باید به سایت ارجاع دهد (خارج از اطلاعات)")
    print("=" * 70)
    for text in [
        "شماره واتساپتون چنده؟",
        "شما نمایندگی در اصفهان دارید؟",
        "امکان اجاره فرش دارید؟",
        "قیمت خودرو چنده؟",
        "سلام میخواستم بدونم ساعت کاریتون چیه؟",
    ]:
        decision = engine.decide(text, Session(conversation_id="f"))
        has_link = config.settings.site_url in decision.text
        mark = "✅" if (decision.rule_id in ("fallback", "faq") and has_link) or decision.rule_id == "faq" else "❌"
        print(f"{mark} «{text}» → {decision.rule_id} | لینک: {has_link}")
        if not mark == "✅":
            findings.append((f"ارجاع «{text}»", "fallback+لینک", decision.rule_id))

    print("\n" + "=" * 70)
    print(" ۷) موتور — سؤالات متداول")
    print("=" * 70)
    for text, expected in [
        ("هزینه ارسال به شیراز چقدره؟", "shipping"),
        ("پرداخت قسطی دارید؟", "payment"),
        ("متراژ ۶ متری دارید؟", None),  # باید محصول ۶ متری شود
        ("جنس نخش چیه؟", "material"),
        ("قالیشویی کی ببریم؟", "care"),
        ("مرجوعی چند روزه؟", "return"),
        ("آدرستون کجاست؟", "address"),
    ]:
        decision = engine.decide(text, Session(conversation_id="q"))
        got = decision.faq_id or (decision.product.id if decision.product else decision.rule_id)
        if expected is None:
            print(f"{'✅' if decision.product else '❌'} «{text}» → {got} (انتظار: محصول)")
        else:
            check(f"«{text}»", got, expected)

    print("\n" + "=" * 70)
    print(" ۸) مقاومت در برابر ورودی خراب")
    print("=" * 70)
    weird = [
        "",
        "   ",
        "\n\n",
        "{site_url}",
        "{unknown}",
        "{{}}",
        "a" * 5000,
        "🏠🏠🏠",
        "\x00\x01\x02",
        "؟؟؟!!!",
        "قیمت" * 300,
    ]
    for idx, text in enumerate(weird):
        try:
            decision = engine.decide(text, Session(conversation_id=f"w{idx}"))
            assert isinstance(decision.text, str)
            print(f"✅ ورودی #{idx} ({len(text)} نویسه) → {decision.rule_id} بدون خطا")
        except Exception as exc:  # noqa: BLE001
            print(f"❌ ورودی #{idx} → خطا: {type(exc).__name__}: {exc}")
            findings.append((f"ورودی خراب #{idx}", "بدون خطا", f"{type(exc).__name__}"))

    print("\n" + "=" * 70)
    print(" ۹) ذخیره‌سازی — مقاومت در برابر داده‌های ناقص")
    print("=" * 70)
    db = Path(__file__).resolve().parents[1] / ".test-tmp" / "diagnose.sqlite3"
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.exists():
        db.unlink()
    store = Storage(db)
    check("مکالمه ناموجود", store.get_session("nope").conversation_id, "nope")
    check("پیام تکراری ۱", store.log_message(message_id="d1", conversation_id="c", direction="in", text="a"), True)
    check("پیام تکراری ۲", store.log_message(message_id="d1", conversation_id="c", direction="in", text="a"), False)
    check("پیام بدون شناسه ۱", store.log_message(message_id=None, conversation_id="c", direction="in", text="a"), True)
    check("پیام بدون شناسه ۲", store.log_message(message_id=None, conversation_id="c", direction="in", text="a"), True)
    store.touch_conversation("c2", user_id=None, post_token=None)
    summary = store.summary()
    check("جمع مکالمات", summary["conversations"], 1, "c2 فقط touch شد بدون ثبت؟")
    print(f"     (آمار: {json.dumps(summary, ensure_ascii=False)})")

    print("\n" + "=" * 70)
    if findings:
        print(f"❌ {len(findings)} مورد نیازمند اصلاح:")
        for label, expected, got in findings:
            print(f"   • {label}\n       انتظار {expected} ولی {got}")
    else:
        print("✅ هیچ ایرادی یافت نشد.")
    print("=" * 70)

    # پاک‌سازی: کاوشگر نباید فایل موقت باقی بگذارد
    for suffix in ("", "-wal", "-shm"):
        try:
            leftover = Path(str(db) + suffix)
            if leftover.exists():
                leftover.unlink()
        except OSError:
            pass

    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
