#!/usr/bin/env python3
"""اجرای سرور ربات پاسخ‌گوی فرش‌یار.

نمونه:

    python run.py                     # با تنظیمات فایل .env
    python run.py --port 8080
    python run.py --check             # فقط بررسی پیکربندی و خروج

پس از اجرا:
    • دریافت رویدادها:  POST http://<host>:<port>/webhook/kenar
    • پنل مدیریت:       http://<host>:<port>/admin
    • بررسی سلامت:      http://<host>:<port>/health
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from farshyar_bot.bot import BotService  # noqa: E402
from farshyar_bot.config import BotConfig, DATA_DIR, Secrets  # noqa: E402
from farshyar_bot.kenar import KenarClient  # noqa: E402
from farshyar_bot.server import build_server  # noqa: E402
from farshyar_bot.storage import Storage  # noqa: E402


def configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        stream=sys.stdout,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="ربات پاسخ‌گوی خودکار فرش‌یار برای دیوار")
    parser.add_argument("--host", help="آدرس اتصال (پیش‌فرض از .env)")
    parser.add_argument("--port", type=int, help="پورت (پیش‌فرض از .env)")
    parser.add_argument("--db", help="مسیر فایل دیتابیس SQLite")
    parser.add_argument("--check", action="store_true", help="فقط بررسی پیکربندی و خروج")
    parser.add_argument("-v", "--verbose", action="store_true", help="لاگ کامل")
    args = parser.parse_args()

    configure_logging(args.verbose)
    log = logging.getLogger("farshyar")

    secrets = Secrets.from_env()
    config = BotConfig(secrets=secrets)
    storage = Storage(args.db or (DATA_DIR / "bot.sqlite3"))

    host = args.host or secrets.host
    port = args.port or secrets.port

    log.info("نام فروشگاه: %s", config.settings.shop_name)
    log.info("لینک سایت: %s", config.settings.site_url)
    log.info("تعداد محصولات فعال: %d", len(config.catalog.active_products()))
    log.info("تعداد سؤالات متداول: %d", len(config.faq.items))
    log.info("دیتابیس: %s", storage.db_path)

    problems = secrets.validate_for_live()
    for problem in problems:
        log.warning("پیکربندی: %s", problem)
    if problems:
        log.warning(
            "سرور بالا می‌آید اما تا تنظیم مقادیر بالا، وب‌هوک دیوار پذیرفته نمی‌شود."
        )
    if secrets.admin_password == "change-me":
        log.warning("رمز پنل مدیریت پیش‌فرض است؛ پیش از انتشار روی سرور آن را عوض کنید.")
    if host not in ("127.0.0.1", "localhost", "::1"):
        log.warning(
            "پنل مدیریت روی آدرس %s در دسترس است. حتماً آن را پشت HTTPS و با رمز قوی "
            "قرار دهید یا مسیر /admin را در Nginx محدود کنید.",
            host,
        )

    if args.check:
        return 0 if not problems else 1

    client = KenarClient(
        secrets.api_key,
        base_url=secrets.api_base_url,
        legacy_base_url=secrets.legacy_api_base_url,
        access_token=secrets.access_token,
    )
    bot = BotService(config, storage, client)

    server = build_server(config, storage, bot, host, port)

    def shutdown(signum, frame):  # noqa: ARG001
        log.info("در حال توقف سرور…")
        server.shutdown()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, shutdown)
        except (ValueError, OSError):  # pragma: no cover - در ویندوز برخی سیگنال‌ها نیست
            pass

    log.info("سرور روی http://%s:%s بالا آمد", host, port)
    log.info("دریافت رویداد: POST http://%s:%s/webhook/kenar", host, port)
    log.info("پنل مدیریت:    http://%s:%s/admin", host, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:  # pragma: no cover
        pass
    finally:
        server.server_close()
        log.info("سرور متوقف شد.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
