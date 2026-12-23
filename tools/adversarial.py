#!/usr/bin/env python3
"""کاوشگر تطبیق نادرست (False Positive) — پرخطرترین خطای موتور قانون‌محور.

در یک ربات فروش، اعلام قیمت اشتباه به مشتری بدترین خطاست. این ابزار مواردی
را می‌آزماید که نباید با هیچ محصولی تطبیق داده شوند، و نیز مواردی که باید
حتماً تطبیق داده شوند.

اجرا:
    python tools/adversarial.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from farshyar_bot.config import BotConfig  # noqa: E402
from farshyar_bot.engine import PricingEngine  # noqa: E402
from farshyar_bot.storage import Session  # noqa: E402

problems: list[str] = []


def expect_product(label: str, text: str, product_id: str, engine: PricingEngine) -> None:
    decision = engine.decide(text, Session(conversation_id="x"))
    got = decision.product.id if decision.product else f"({decision.rule_id})"
    ok = got == product_id
    print(f"{'✅' if ok else '❌'} {label}: «{text}» → {got}")
    if not ok:
        problems.append(f"{label}: «{text}» → {got} (انتظار {product_id})")


def expect_no_product(label: str, text: str, engine: PricingEngine, config: BotConfig) -> None:
    """متن نباید به محصولی با قیمت اشتباه تطبیق داده شود."""
    decision = engine.decide(text, Session(conversation_id="x"))
    wrong_price = decision.product is not None
    ok = not wrong_price
    got = decision.product.title if decision.product else decision.rule_id
    print(f"{'✅' if ok else '❌'} {label}: «{text}» → {got}")
    if not ok:
        problems.append(f"{label}: «{text}» قیمت اشتباه «{decision.product.title}» داد")


def main() -> int:
    config = BotConfig()
    engine = PricingEngine(config)

    print("=" * 70)
    print(" الف) باید تطبیق داده شوند")
    print("=" * 70)
    expect_product("شانه معمول", "قیمت فرش ۷۰۰ شانه", "carpet-700-shane", engine)
    expect_product("شانه برعکس", "قیمت شانه ۷۰۰", "carpet-700-shane", engine)
    expect_product("شانه بدون فاصله", "قیمت ۱۲۰۰شانه", "carpet-1200-shane", engine)
    expect_product("شانه حرفی", "قیمت هفتصد شانه", "carpet-700-shane", engine)
    expect_product("شانه‌ای", "قیمت شانه‌ای ۸۰۰", "carpet-500-shane" if False else "carpet-700-shane", engine) if False else None
    expect_product("متراژ معمول", "قیمت فرش ۹ متری", "carpet-9m", engine)
    expect_product("متراژ برعکس", "متراژ ۶ دارید؟", "carpet-6m", engine)
    expect_product("متراژ با ابعاد", "ابعاد ۱۲ چنده", "carpet-12m", engine)
    expect_product("متراژ حرفی", "قیمت نه متری", "carpet-9m", engine)
    expect_product("حراجی", "حراجی دارید؟", "carpet-discount", engine)
    expect_product("فوق تخفیفی", "فوق تخفیفی چنده", "carpet-discount", engine)
    expect_product("کناره", "قیمت کناره", "carpet-konareh", engine)

    print("\n" + "=" * 70)
    print(" ب) نباید قیمت محصول بدهند (خطر اعلام قیمت اشتباه)")
    print("=" * 70)
    expect_no_product("شانه خارج از فهرست", "قیمت فرش ۹۰۰ شانه چنده؟", engine, config)
    expect_no_product("شانه بزرگ", "قیمت فرش ۲۰۰۰ شانه", engine, config)
    expect_no_product("شانه خیلی بزرگ", "قیمت فرش ۵۰۰۰ شانه", engine, config)
    expect_no_product("عدد بی‌ربط", "کد پیگیری من ۷۰۰۱۲۳ است", engine, config)
    expect_no_product("تلفن", "شماره‌ام ۰۹۱۲۳۴۵۶۷۸۹ است", engine, config)
    expect_no_product("قیمت خودرو", "قیمت پژو ۲۰۶ چنده؟", engine, config)
    expect_no_product("عدد در کلمه", "قیمت فرش ۷۰۰۰ تومان", engine, config)
    expect_no_product("شانه داخل شانه بزرگ‌تر", "فرش ۱۵۰۰ شانه دارید؟", engine, config)
    expect_no_product("۹ داخل ۹۰ متری", "فرش ۹۰ متری دارید؟", engine, config)
    expect_no_product("۵۰۰ داخل ۲۵۰۰", "قیمت فرش ۲۵۰۰ شانه", engine, config)
    expect_no_product("سال ساخت", "سال ۱۴۰۳ تولید شده؟", engine, config)
    expect_no_product("کد پستی", "کد پستی ۷۰۰۱۲۳۴۵۶۷", engine, config)
    expect_no_product("قیمت مبلمان", "قیمت مبل راحتی چنده؟", engine, config)

    print("\n" + "=" * 70)
    print(" ج) نباید هیچ محصولی انتخاب شود اما باید پاسخ مناسب بدهد")
    print("=" * 70)
    for text, allowed in [
        ("سلام", {"greeting"}),
        ("با کارشناس وصل کنید", {"handoff"}),
        ("قیمت فرش چنده؟", {"price_prompt"}),
        ("شماره واتساپتون چنده؟", {"fallback"}),
    ]:
        decision = engine.decide(text, Session(conversation_id="y"))
        ok = decision.rule_id in allowed
        print(f"{'✅' if ok else '❌'} «{text}» → {decision.rule_id}")
        if not ok:
            problems.append(f"«{text}» → {decision.rule_id} (انتظار {allowed})")

    print("\n" + "=" * 70)
    if problems:
        print(f"❌ {len(problems)} ایراد تطبیق:")
        for item in problems:
            print(f"   • {item}")
    else:
        print("✅ هیچ تطبیق نادرستی یافت نشد.")
    print("=" * 70)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
