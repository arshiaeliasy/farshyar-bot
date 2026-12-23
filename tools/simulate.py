#!/usr/bin/env python3
"""ابزار خط فرمان برای آزمودن موتور پاسخ‌گویی بدون اتصال به دیوار.

نمونه‌ها:

    python tools/simulate.py "سلام"
    python tools/simulate.py "قیمت فرش ۷۰۰ شانه چنده؟"
    python tools/simulate.py "فرش ۹ متری دارید؟"
    python tools/simulate.py "فوق‌تخفیف‌ها چنده؟"
    python tools/simulate.py "ارسال به شیراز چطوره؟"
    python tools/simulate.py "شماره واتساپتون چنده؟"       # باید لینک سایت بدهد
    python tools/simulate.py --conversation "سلام" "قیمت ۱۲۰۰ شانه"   # شبیه‌سازی یک مکالمه
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from farshyar_bot.config import BotConfig  # noqa: E402
from farshyar_bot.engine import PricingEngine  # noqa: E402
from farshyar_bot.storage import Session  # noqa: E402


def show(text: str, engine: PricingEngine, session: Session) -> None:
    decision = engine.decide(text, session)
    print("─" * 66)
    print(f"پیام مشتری : {text}")
    print(f"قانون      : {decision.rule_id}")
    if decision.product:
        print(f"محصول      : {decision.product.title}")
    if decision.faq_id:
        print(f"سؤال متداول: {decision.faq_id}")
    print(f"دکمه       : {'دارد' if decision.needs_buttons else 'ندارد'}")
    print(f"وضعیت بعد  : {decision.state}")
    if decision.debug:
        print(f"جزئیات     : {json.dumps(decision.debug, ensure_ascii=False)}")
    print("پاسخ ربات  :")
    for row in decision.text.splitlines():
        print(f"    {row}")
    session.awaiting = decision.state
    if decision.product:
        session.last_product_id = decision.product.id
    if decision.faq_id and decision.faq_id not in session.seen_faqs:
        session.seen_faqs.append(decision.faq_id)


def main() -> int:
    parser = argparse.ArgumentParser(description="شبیه‌ساز پاسخ ربات فرش‌یار")
    parser.add_argument("messages", nargs="+", help="متن پیام‌های مشتری")
    parser.add_argument("--conversation", action="store_true", help="پیام‌ها را در یک مکالمهٔ پیوسته اجرا کن")
    args = parser.parse_args()

    config = BotConfig()
    engine = PricingEngine(config)
    print(f"فروشگاه: {config.settings.shop_name} | سایت: {config.settings.site_url}")

    session = Session(conversation_id="cli")
    if args.conversation:
        for message in args.messages:
            show(message, engine, session)
    else:
        for message in args.messages:
            show(message, engine, Session(conversation_id="cli"))
    print("─" * 66)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
