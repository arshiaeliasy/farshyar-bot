#!/usr/bin/env python3
"""ابزار «اثبات امکان اتصال» — مرحلهٔ اول پروژه.

این ابزار دقیقاً همان چیزی است که کارفرما خواسته: پیش از شروع پیاده‌سازی
کامل، ثابت می‌کند که دریافت و ارسال پیام واقعی از طریق API رسمی کنار دیوار
امکان‌پذیر است.

چه کار می‌کند؟
  ۱. بررسی می‌کند کلید API، کلید شناسایی وب‌هوک و نامک برنامه تنظیم شده‌اند.
  ۲. وضعیت شبکه و دسترسی به سرورهای دیوار را بررسی می‌کند.
  ۳. آزمایش می‌کند که آیا مسیر «ارسال پیام چت‌بات» با کلید API کار می‌کند یا
     به توکن OAuth هم نیاز دارد (تنها ابهام باقی‌مانده در مستندات رسمی).
  ۴. گزینه‌ای برای ارسال یک پیام آزمایشی واقعی به یک مکالمه دارد.

نمونهٔ اجرا:

    # فقط بررسی پیکربندی و پاسخ‌های سرور دیوار (هیچ پیامی ارسال نمی‌شود)
    python tools/verify_kenar.py

    # ارسال پیام آزمایشی واقعی به یک مکالمه
    python tools/verify_kenar.py --conversation-id <conversation_id> --send

    # نمایش درخواست خامی که ارسال می‌شود (برای مستندسازی مرحلهٔ اول)
    python tools/verify_kenar.py --conversation-id <id> --dry-run
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from farshyar_bot.config import Secrets  # noqa: E402
from farshyar_bot.kenar import KenarClient, KenarError  # noqa: E402

OK = "✅"
WARN = "⚠️"
BAD = "❌"
INFO = "ℹ️"


def line(symbol: str, text: str) -> None:
    print(f"{symbol} {text}")


def probe(url: str, method: str = "GET", headers: dict[str, str] | None = None, timeout: int = 15):
    """درخواست خام بزن و کد وضعیت + بدنه را برگردان (بدون دنبال‌کردن ریدایرکت)."""
    request_headers = {"Accept": "application/json", "User-Agent": "FarshyarBot-Verifier/1.0"}
    request_headers.update(headers or {})
    req = urllib.request.Request(url, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace"), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            body = ""
        return exc.code, body, dict(exc.headers.items())
    except Exception as exc:
        return None, str(exc), {}


def explain(status: int | None) -> str:
    if status is None:
        return "عدم دسترسی به شبکه یا خطای اتصال"
    if status in (200, 201, 202, 204):
        return "موفق — مسیر و دسترسی درست است"
    if status == 400:
        return "مسیر و کلید پذیرفته شد، اما ورودی ناقص/نامعتبر است (نشانهٔ خوب)"
    if status == 401:
        return "کلید API نامعتبر است یا ارسال نشده"
    if status == 403:
        return "کلید API معتبر است اما دسترسی لازم به این سرویس داده نشده"
    if status == 404:
        return "این مسیر روی سرور وجود ندارد"
    if status == 412:
        return "پیام به‌دلیل محدودیت گیرنده تحویل نشد (یعنی ارسال شما پذیرفته شده بود)"
    if status == 429:
        return "محدودیت نرخ درخواست (سهمیهٔ روزانه/دقیقه‌ای)"
    if status and 500 <= status < 600:
        return "خطای سمت سرور دیوار"
    return "وضعیت نامشخص"


def main() -> int:
    parser = argparse.ArgumentParser(description="اثبات امکان اتصال به API رسمی کنار دیوار")
    parser.add_argument("--conversation-id", help="شناسهٔ مکالمه برای ارسال پیام آزمایشی")
    parser.add_argument("--send", action="store_true", help="پیام آزمایشی واقعی ارسال کن")
    parser.add_argument("--dry-run", action="store_true", help="فقط درخواست خام را نشان بده")
    parser.add_argument("--text", default="سلام، این یک پیام آزمایشی از ربات فرش‌یار است.", help="متن پیام آزمایشی")
    args = parser.parse_args()

    secrets = Secrets.from_env()
    failures: list[str] = []

    print("=" * 68)
    print(" مرحلهٔ اول: بررسی امکان اتصال به API رسمی کنار دیوار")
    print("=" * 68)

    # ---------------------------------------------------------- ۱) پیکربندی
    print("\n[۱] بررسی پیکربندی")
    problems = secrets.validate_for_live()
    if problems:
        for problem in problems:
            line(BAD, problem)
            failures.append(problem)
    else:
        line(OK, "کلید API، کلید شناسایی وب‌هوک و نامک برنامه تنظیم شده‌اند.")
    line(INFO, f"آدرس سرویس: {secrets.api_base_url}")
    if secrets.access_token:
        line(INFO, "توکن OAuth تنظیم شده است (در صورت نیاز ارسال می‌شود).")
    else:
        line(WARN, "توکن OAuth تنظیم نشده است؛ ابتدا بدون آن آزمایش می‌شود.")

    # -------------------------------------------------------------- ۲) شبکه
    print("\n[۲] بررسی دسترسی به سرورهای دیوار")
    for url in (secrets.api_base_url, secrets.legacy_api_base_url):
        status, _, _ = probe(url, timeout=12)
        if status is None:
            line(BAD, f"{url} — در دسترس نیست")
            failures.append(f"عدم دسترسی به {url}")
        else:
            line(OK, f"{url} — پاسخ HTTP {status} (سرور در دسترس است)")

    # -------------------------------------------------- ۳) مسیر ارسال پیام
    print("\n[۳] آزمایش مسیرهای ارسال پیام چت‌بات")
    if not secrets.api_key:
        line(BAD, "بدون کلید API امکان آزمایش وجود ندارد.")
        return _finish(failures)

    client = KenarClient(
        secrets.api_key,
        base_url=secrets.api_base_url,
        legacy_base_url=secrets.legacy_api_base_url,
        access_token=secrets.access_token,
        max_retries=1,
    )

    if not args.conversation_id:
        # بدون conversation id فقط پاسخ «مسیر وجود دارد یا نه» را می‌سنجیم.
        line(INFO, "شناسهٔ مکالمه داده نشده؛ فقط وجود مسیرها بررسی می‌شود.")
        for template in KenarClient.BOT_PATHS:
            url = f"{secrets.api_base_url}{template.format(conversation_id='verification-probe')}"
            status, body, _ = probe(
                url,
                method="POST",
                headers={
                    "X-Api-Key": secrets.api_key,
                    "Content-Type": "application/json",
                    "Content-Length": "2",
                },
            )
            line(OK if status not in (404, None) else BAD, f"{template}")
            line(INFO, f"    پاسخ {status}: {explain(status)}")
            if body:
                line(INFO, f"    بدنه: {body[:220]}")
        print("\n" + "-" * 68)
        line(INFO, "برای اثبات نهایی، شناسهٔ مکالمه را با --conversation-id بدهید.")
        return _finish(failures)

    payload = {"type": "TEXT", "text_message": args.text}
    for template in KenarClient.BOT_PATHS:
        url = f"{secrets.api_base_url}{template.format(conversation_id=args.conversation_id)}"
        headers = {"X-Api-Key": secrets.api_key, "Content-Type": "application/json"}
        if secrets.access_token:
            headers["Authorization"] = f"Bearer {secrets.access_token}"

        print(f"\n  مسیر: {template}")
        print(f"  هدرها: {json.dumps({k: ('***' if 'Key' in k or k == 'Authorization' else v) for k, v in headers.items()}, ensure_ascii=False)}")
        print(f"  بدنه: {json.dumps(payload, ensure_ascii=False)}")

        if args.dry_run or not args.send:
            if not args.send:
                line(INFO, "پیام واقعی ارسال نشد (برای ارسال، --send را اضافه کنید).")
            continue

        # ارسال واقعی با کلاینت اصلی (شامل تلاش مجدد و مدیریت خطاهای ۴۲۹)
        try:
            response = client.send_bot_message(
                args.conversation_id,
                args.text,
                path_template=template,
            )
            line(OK, f"پاسخ سرور: HTTP {response.status}")
            line(INFO, f"بدنه: {json.dumps(response.body, ensure_ascii=False) if not isinstance(response.body, str) else response.body[:300]}")
            line(OK, "ارسال پیام واقعی با موفقیت انجام شد — امکان اتصال اثبات شد.")
            return _finish(failures)
        except KenarError as exc:
            line(WARN, f"ناموفق: {exc}")

    if args.send:
        line(WARN, "هیچ‌کدام از مسیرها با تنظیمات فعلی موفق نشد.")
        line(INFO, "راهنمای رفع مشکل:")
        line(INFO, "  • اگر پاسخ ۴۰۳ گرفتید: در پنل کنار، دسترسی CHAT_BOT_SEND_MESSAGE را به کلید API بدهید.")
        line(INFO, "  • اگر پاسخ ۴۰۱ گرفتید: مقدار FARSHYAR_API_KEY را بررسی کنید.")
        line(INFO, "  • اگر پاسخ ۴۰۴ گرفتید: مسیر فعال در حساب شما متفاوت است؛ پاسخ خام را برای پشتیبانی کنار بفرستید.")
        failures.append("ارسال پیام آزمایشی موفق نشد")

    return _finish(failures)


def _finish(failures: list[str]) -> int:
    print("\n" + "=" * 68)
    if failures:
        print(f"{BAD} نتیجه: {len(failures)} مورد نیازمند رسیدگی است.")
        for item in failures:
            print(f"   • {item}")
        print("=" * 68)
        return 1
    print(f"{OK} نتیجه: بررسی‌ها بدون خطا انجام شد.")
    print("=" * 68)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
