#!/usr/bin/env python3
"""شبیه‌ساز رویداد دیوار برای تست محلی وب‌هوک.

یک درخواست کاملاً مشابه درخواست واقعی کنار دیوار به سرور ربات می‌فرستد تا
بتوان کل مسیر «دریافت وب‌هوک -> قانون‌محور -> پاسخ» را بدون اتصال به دیوار
آزمود. Rبات در حالت شبیه‌سازی، پاسخ را به دیوار نمی‌فرستد مگر آدرس API واقعی
تنظیم شده باشد.

نمونه:

    python run.py --port 8080                      # در یک ترمینال
    python tools/mock_event.py "قیمت فرش ۷۰۰ شانه"  # در ترمینال دیگر
    python tools/mock_event.py "سلام" --conversation conv-demo
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from farshyar_bot.config import load_env_file  # noqa: E402


def build_raw_event(conversation_id: str, message_id: str, text: str, sender_type: str) -> dict:
    """بدنهٔ رویداد ``NEW_CHATBOT_MESSAGE`` طبق مستندات رسمی کنار."""
    return {
        "type": "NEW_CHATBOT_MESSAGE",
        "new_chatbot_message": {
            "text": text,
            "id": message_id,
            "conversation": {"id": conversation_id, "type": "BOT"},
            "sender": {"type": sender_type},
            "type": "TEXT",
            "sent_at": 1729429926140000,
        },
    }


def main() -> int:
    env = load_env_file()
    parser = argparse.ArgumentParser(description="شبیه‌ساز رویداد وب‌هوک کنار دیوار")
    parser.add_argument("text", help="متن پیام مشتری")
    parser.add_argument("--url", default=f"http://127.0.0.1:{env.get('FARSHYAR_PORT', '8080')}/webhook/kenar")
    parser.add_argument("--conversation", default=None, help="شناسهٔ مکالمه (پیش‌فرض تصادفی)")
    parser.add_argument("--key", default=env.get("FARSHYAR_WEBHOOK_AUTH_KEY", ""), help="کلید شناسایی وب‌هوک")
    parser.add_argument("--message-id", default=None)
    parser.add_argument("--from-bot", action="store_true", help="رویداد را از طرف ربات بفرست (باید نادیده گرفته شود)")
    parser.add_argument("--raw", action="store_true", help="فقط بدنهٔ JSON را نشان بده و ارسال نکن")
    args = parser.parse_args()

    conversation_id = args.conversation or f"conv-{uuid.uuid4().hex[:8]}"
    message_id = args.message_id or str(uuid.uuid4().int)[:12]
    payload = build_raw_event(
        conversation_id, message_id, args.text, "BOT" if args.from_bot else "HUMAN"
    )
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    if args.raw:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if not args.key:
        print("⚠️  کلید شناسایی وب‌هوک تنظیم نشده است (FARSHYAR_WEBHOOK_AUTH_KEY).")
        print("    سرور درخواست بدون کلید صحیح را با خطای ۴۰۱ رد می‌کند.")

    request = urllib.request.Request(
        args.url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": args.key,
        },
    )
    print(f"→ ارسال به {args.url}")
    print(f"  مکالمه: {conversation_id} | پیام: {message_id}")
    print(f"  متن: {args.text}")
    try:
        with urllib.request.urlopen(request, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            print(f"\n← HTTP {resp.status}")
            try:
                print(json.dumps(json.loads(raw), ensure_ascii=False, indent=2))
            except json.JSONDecodeError:
                print(raw)
            return 0
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        print(f"\n← HTTP {exc.code}\n{raw}")
        return 1
    except Exception as exc:
        print(f"\n✗ اتصال ناموفق: {exc}")
        print("  مطمئن شوید سرور با «python run.py» در حال اجرا است.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
