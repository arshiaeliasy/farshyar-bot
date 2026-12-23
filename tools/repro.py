#!/usr/bin/env python3
"""بازتولید خطای وب‌هوک با نمایش کامل ردِ خطا (traceback).

این ابزار دقیقاً همان مسیری را طی می‌کند که سرور در پردازش رویداد طی می‌کند،
اما استثناها را پنهان نمی‌کند.
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from farshyar_bot.bot import BotService, parse_event  # noqa: E402
from farshyar_bot.config import BotConfig  # noqa: E402
from farshyar_bot.storage import Storage  # noqa: E402


class NoopSender:
    def send_bot_message(self, conversation_id, text, *, buttons=None, msg_type="TEXT", **kwargs):
        print(f"    [ارسال] {text[:60]!r}…")
        return {"conversation_id": conversation_id}


def main() -> int:
    config = BotConfig()
    db = Path(__file__).resolve().parents[1] / ".test-tmp" / "repro.sqlite3"
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.exists():
        db.unlink()
    storage = Storage(db)
    bot = BotService(config, storage, NoopSender())

    payload = {
        "type": "NEW_CHATBOT_MESSAGE",
        "new_chatbot_message": {
            "text": "سلام",
            "id": "R1",
            "conversation": {"id": "repro-1", "type": "BOT"},
            "sender": {"type": "HUMAN"},
            "type": "TEXT",
            "sent_at": 1729429926140000,
        },
    }

    print("۱) آزمون parse_event")
    event = parse_event(payload)
    print(f"   نتیجه: {event}")

    print("\n۲) آزمون handle_payload")
    try:
        result = bot.handle_payload(payload)
        print(f"   نتیجه: status={result.status} rules={result.rules}")
    except Exception:
        print("   ❌ استثنا:")
        traceback.print_exc()
        return 1

    print("\n۳) آزمون handle_event مستقیم")
    try:
        result = bot.handle_event(event)
        print(f"   نتیجه: status={result.status} rules={result.rules}")
    except Exception:
        print("   ❌ استثنا:")
        traceback.print_exc()
        return 1

    print("\n✅ هیچ استثنایی رخ نداد.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
