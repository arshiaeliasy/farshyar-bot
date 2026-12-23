"""سرور وب: دریافت وب‌هوک دیوار + پنل مدیریت ساده.

نقاط انتهایی:

• ``GET  /health``                     بررسی سلامت سرویس
• ``POST /webhook/kenar``              دریافت رویدادهای دیوار (وب‌هوک رسمی)
• ``GET  /admin``                      پنل مدیریت (احراز هویت Basic)
• ``POST /admin/settings``             ذخیرهٔ تنظیمات کلی
• ``POST /admin/prices``               ذخیرهٔ لیست قیمت‌ها
• ``POST /admin/faq``                  ذخیرهٔ سؤالات متداول
• ``GET  /admin/conversations``        گزارش مکالمات
• ``GET  /admin/conversation?id=...``  جزئیات یک مکالمه
• ``POST /admin/test-reply``           تست موتور قانون‌محور بدون ارسال واقعی
"""

from __future__ import annotations

import base64
import hmac
import html
import json
import logging
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .bot import BotService, parse_event
from .config import BotConfig
from .engine import PricingEngine
from .storage import Storage

logger = logging.getLogger(__name__)

STATIC_CSS = """
:root { --bg:#0f1720; --card:#182430; --ink:#eaf2f8; --muted:#93a4b3; --accent:#2f9e63; --line:#26374a; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink);
  font-family: Tahoma, "Iranian Sans", "Segoe UI", sans-serif; direction: rtl; }
header { background:#12202b; border-bottom:1px solid var(--line); padding:16px 24px; }
header h1 { margin:0; font-size:18px; }
header .sub { color:var(--muted); font-size:12px; margin-top:4px; }
nav { display:flex; gap:8px; padding:12px 24px; background:#101a23; border-bottom:1px solid var(--line); flex-wrap:wrap; }
nav a { color:var(--ink); text-decoration:none; padding:8px 14px; border-radius:8px; background:#1b2a38; font-size:13px; }
nav a.active, nav a:hover { background:var(--accent); }
main { padding:24px; max-width:1150px; margin:0 auto; }
.cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:14px; margin-bottom:22px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:16px; }
.card .k { color:var(--muted); font-size:12px; }
.card .v { font-size:26px; font-weight:bold; margin-top:6px; }
table { width:100%; border-collapse:collapse; background:var(--card); border-radius:12px; overflow:hidden; font-size:13px; }
th, td { padding:10px 12px; text-align:right; border-bottom:1px solid var(--line); }
th { background:#132130; color:var(--muted); font-weight:normal; }
tr:last-child td { border-bottom:none; }
textarea { width:100%; min-height:420px; background:#0c1620; color:var(--ink); border:1px solid var(--line);
  border-radius:10px; padding:14px; font-family:Consolas,Menlo,monospace; font-size:12px; direction:ltr; text-align:left; }
input[type=text], input[type=number] { background:#0c1620; color:var(--ink); border:1px solid var(--line);
  border-radius:8px; padding:9px 11px; width:100%; }
button { background:var(--accent); color:#fff; border:none; border-radius:9px; padding:11px 20px;
  font-family:inherit; font-size:14px; cursor:pointer; margin-top:12px; }
button:hover { filter:brightness(1.1); }
.hint { color:var(--muted); font-size:12px; margin:8px 0 14px; line-height:1.9; }
.flash { background:#1d3a2a; border:1px solid var(--accent); padding:11px 15px; border-radius:9px; margin-bottom:16px; font-size:13px; }
.err { background:#3a1d1d; border-color:#c0504d; }
.msg { padding:11px 14px; border-radius:11px; margin-bottom:9px; font-size:13px; line-height:1.9; white-space:pre-wrap; }
.msg.in { background:#1b2a38; }
.msg.out { background:#1d3a2a; }
.msg .m { color:var(--muted); font-size:11px; display:block; margin-bottom:5px; }
.grid2 { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
@media(max-width:760px){ .grid2{grid-template-columns:1fr;} }
.badge { background:#1b2a38; border-radius:6px; padding:2px 7px; font-size:11px; color:var(--muted); }
"""


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else "-"))


class AdminAuth:
    def __init__(self, user: str, password: str) -> None:
        self.user = user or "admin"
        self.password = password or ""

    def check(self, header: str | None) -> bool:
        if not header or not header.lower().startswith("basic "):
            return False
        try:
            decoded = base64.b64decode(header.split(" ", 1)[1]).decode("utf-8")
        except Exception:
            return False
        user, _, password = decoded.partition(":")
        return hmac.compare_digest(user, self.user) and hmac.compare_digest(password, self.password)


class AppContext:
    """نگه‌دارندهٔ وابستگی‌های مشترک سرور."""

    def __init__(self, config: BotConfig, storage: Storage, bot: BotService) -> None:
        self.config = config
        self.storage = storage
        self.bot = bot
        self.auth = AdminAuth(config.secrets.admin_user, config.secrets.admin_password)


class Handler(BaseHTTPRequestHandler):
    server_version = "FarshyarBot/1.0"
    context: AppContext  # توسط سرور مقداردهی می‌شود

    #: حداکثر حجم مجاز بدنهٔ درخواست. رویدادهای دیوار چند کیلوبایت بیشتر
    #: نیستند؛ سقف سخاوتمندانه اما محدود، از مصرف بی‌رویهٔ حافظه جلوگیری می‌کند.
    MAX_BODY_BYTES = 256 * 1024

    #: نشانهٔ اینکه بدنهٔ درخواست جاری رد شده و پاسخ مناسب قبلاً فرستاده شده.
    _body_rejected: bool = False

    # --------------------------------------------------------------- helpers
    def log_message(self, fmt: str, *args: Any) -> None:  # pragma: no cover
        logger.info("%s - %s", self.address_string(), fmt % args)

    def _send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        """ارسال پاسخ؛ قطع اتصال توسط گیرنده خطا محسوب نمی‌شود.

        اگر کلاینت پیش از پایان پاسخ اتصال را ببندد (که در ترافیک واقعی رخ
        می‌دهد)، ``sendall`` استثنا می‌دهد. این حالت خطای سرویس نیست و نباید
        traceback در لاگ تولید کند.
        """
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
            logger.debug("گیرنده پیش از پایان پاسخ اتصال را بست (%s).", type(exc).__name__)
            self.close_connection = True

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _html(self, status: int, markup: str, extra: dict[str, str] | None = None) -> None:
        self._send(status, markup.encode("utf-8"), "text/html; charset=utf-8", extra)

    #: حداکثر حجمی که برای «تخلیه» خوانده و دور ریخته می‌شود. بدنه بزرگ‌تر از
    #: این مقدار، پاسخ می‌گیرد و اتصال بسته می‌شود.
    MAX_DRAIN_BYTES = 32 * 1024 * 1024

    def _drain_body(self, limit: int | None = None) -> None:
        """خواندن و دور ریختن بدنهٔ درخواست به‌صورت تکه‌تکه.

        اگر پیش از خواندن بدنه پاسخ بدهیم، برخی کلاینت‌ها (و سیستم‌عامل) اتصال
        را با RST قطع می‌کنند و به‌جای پاسخ تمیز، خطای شبکه می‌بینند. این
        مسیر تضمین می‌کند پاسخ خطا سالم به گیرنده برسد.

        داده‌ها در حافظه نگه داشته نمی‌شوند؛ هر تکه پس از خواندن دور ریخته
        می‌شود، بنابراین مصرف حافظه ثابت می‌ماند.
        """
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return
        if length <= 0:
            return
        remaining = min(length, limit if limit is not None else self.MAX_DRAIN_BYTES)
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 65536))
            if not chunk:
                break
            remaining -= len(chunk)

    def _read_raw_body(self) -> bytes | None:
        """خواندن بدنهٔ درخواست با رعایت سقف حجم.

        اگر بدنه از سقف بزرگ‌تر باشد، پاسخ ۴۱۳ همین‌جا فرستاده می‌شود و
        ``None`` برمی‌گردد. فراخوان باید در این حالت فوراً بازگردد تا پاسخ
        دومی ارسال نشود.
        """
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            length = 0
        if length < 0:
            length = 0
        if length > self.MAX_BODY_BYTES:
            logger.warning(
                "بدنهٔ درخواست %d بایت است و از سقف %d بیشتر؛ رد شد.",
                length,
                self.MAX_BODY_BYTES,
            )
            self._body_rejected = True
            # بدنه دور ریخته می‌شود تا کلاینت پاسخ تمیز ۴۱۳ بگیرد (نه قطع اتصال)
            self._drain_body(limit=self.MAX_DRAIN_BYTES)
            self._json(413, {"status": "payload_too_large", "limit": self.MAX_BODY_BYTES})
            return None
        return self.rfile.read(length) if length else b""

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_raw_body()
        if not raw:
            return {}
        text = raw.decode("utf-8", errors="replace")
        content_type = (self.headers.get("Content-Type") or "").lower()
        if "application/json" in content_type:
            try:
                parsed = json.loads(text)
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return {}
        # فرم HTML
        return {k: v[0] for k, v in urllib.parse.parse_qs(text, keep_blank_values=True).items()}

    def _read_body_text(self) -> str:
        raw = self._read_raw_body()
        if not raw:
            return ""
        return raw.decode("utf-8", errors="replace")

    def _require_admin(self) -> bool:
        if self.context.auth.check(self.headers.get("Authorization")):
            return True
        self._send(
            401,
            "دسترسی نیازمند ورود است.".encode("utf-8"),
            "text/plain; charset=utf-8",
            {"WWW-Authenticate": 'Basic realm="Farshyar Bot Admin"'},
        )
        return False

    # ------------------------------------------------------------------ GET
    def do_GET(self) -> None:  # noqa: N802
        # وضعیت هر درخواست باید تازه باشد: یک اتصال keep-alive چند درخواست
        # را پشت سر هم پردازش می‌کند و نباید نشانهٔ «بدنهٔ ردشده» را به
        # درخواست بعدی منتقل کند.
        self._body_rejected = False
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = urllib.parse.parse_qs(parsed.query)

        if path == "/health":
            summary = self.context.storage.summary()
            self._json(
                200,
                {
                    "status": "ok",
                    "service": "farshyar-divar-bot",
                    "conversations": summary["conversations"],
                    "incoming_messages": summary["incoming_messages"],
                    "outgoing_messages": summary["outgoing_messages"],
                    "send_errors": summary["send_errors"],
                },
            )
            return

        if path == "/static/app.css":
            self._send(200, STATIC_CSS.encode("utf-8"), "text/css; charset=utf-8")
            return

        if path.startswith("/admin"):
            if not self._require_admin():
                return
            self._admin_get(path, query)
            return

        self._send(404, "یافت نشد.".encode("utf-8"), "text/plain; charset=utf-8")

    def _admin_get(self, path: str, query: dict[str, list[str]]) -> None:
        flash = (query.get("msg") or [""])[0]
        error = (query.get("err") or [""])[0]

        if path == "/admin":
            self._html(200, self._page_dashboard(flash, error))
            return
        if path == "/admin/prices":
            self._html(200, self._page_prices(flash, error))
            return
        if path == "/admin/faq":
            self._html(200, self._page_faq(flash, error))
            return
        if path == "/admin/settings":
            self._html(200, self._page_settings(flash, error))
            return
        if path == "/admin/conversations":
            self._html(200, self._page_conversations(flash, error))
            return
        if path == "/admin/conversation":
            conversation_id = (query.get("id") or [""])[0]
            self._html(200, self._page_conversation(conversation_id, flash, error))
            return
        if path == "/admin/test":
            self._html(200, self._page_test((query.get("text") or [""])[0], None))
            return
        self._send(404, "صفحه یافت نشد.".encode("utf-8"), "text/plain; charset=utf-8")

    def do_HEAD(self) -> None:  # noqa: N802
        """پاسخ به درخواست HEAD (برای سرویس‌های پایش و health check).

        بدنه ارسال نمی‌شود چون ``_send`` برای HEAD آن را حذف می‌کند.
        """
        self.do_GET()

    # ----------------------------------------------------------------- POST
    def do_POST(self) -> None:  # noqa: N802
        self._body_rejected = False
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"

        if path == "/webhook/kenar":
            self._handle_webhook()
            return

        if path.startswith("/admin"):
            if not self._require_admin():
                return
            self._admin_post(path)
            return

        self._send(404, "یافت نشد.".encode("utf-8"), "text/plain; charset=utf-8")

    def _handle_webhook(self) -> None:
        provided = self.headers.get("Authorization") or self.headers.get("authorization")
        if not self.context.bot.verify_webhook_auth(provided):
            logger.warning("درخواست وب‌هوک با کلید شناسایی نامعتبر رد شد.")
            self._drain_body()
            self._json(401, {"status": "unauthorized"})
            return

        raw = self._read_body_text()
        if getattr(self, "_body_rejected", False):
            # پاسخ ۴۱۳ قبلاً فرستاده شده است؛ نباید پاسخ دومی ارسال شود.
            return
        try:
            payload = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            logger.warning("بدنهٔ وب‌هوک JSON معتبر نبود؛ نادیده گرفته شد.")
            self._json(200, {"status": "ignored"})
            return
        if not isinstance(payload, dict):
            self._json(200, {"status": "ignored"})
            return

        event = parse_event(payload)
        if event is None:
            # رویدادهای غیرچت (مثل تغییر آگهی) را با ۲۰۰ تأیید می‌کنیم تا دیوار
            # مرتباً دوباره ارسال نکند.
            self._json(200, {"status": "ignored"})
            return

        try:
            result = self.context.bot.handle_event(event)
        except Exception as exc:  # pragma: no cover - محافظت از حلقهٔ وب‌هوک
            logger.exception("خطای غیرمنتظره در پردازش رویداد: %s", exc)
            self._json(500, {"status": "error"})
            return

        self._json(
            200,
            {
                "status": result.status,
                "detail": result.detail,
                "rules": result.rules,
                "reply_sent": result.reply_sent,
            },
        )

    def _admin_post(self, path: str) -> None:
        """ذخیرهٔ تنظیمات از پنل.

        نتیجه مستقیماً رندر می‌شود (بدون ریدایرکت ۳۰۳). دلیل: برخی کلاینت‌ها و
        پراکسی‌ها در ریدایرکت هدر احراز هویت را حذف می‌کنند و کاربر بعد از
        ذخیره، خطای ۴۰۱ می‌بیند.
        """
        if getattr(self, "_body_rejected", False):
            # پاسخ ۴۱۳ قبلاً فرستاده شده؛ نباید تنظیمات خالی ذخیره شود.
            return

        if path == "/admin/settings":
            try:
                raw_body = self._read_body_text()
                payload = json.loads(raw_body) if raw_body.strip() else None
                if not isinstance(payload, dict) or not payload:
                    raise ValueError("بدنهٔ درخواست خالی یا نامعتبر است؛ تنظیمات تغییر نکرد.")
                self.context.config.save_settings(payload)
            except Exception as exc:
                self._html(400, self._page_settings("", f"ذخیره ناموفق: {exc}"))
                return
            self._html(200, self._page_settings("تنظیمات با موفقیت ذخیره شد و همان لحظه اعمال شد.", ""))
            return

        if path == "/admin/prices":
            try:
                raw_body = self._read_body_text()
                payload = json.loads(raw_body) if raw_body.strip() else {}
                products = payload.get("products")
                if not isinstance(products, list) or not products:
                    raise ValueError("کلید products باید یک لیست غیرخالی باشد.")
                for item in products:
                    if not isinstance(item, dict) or "id" not in item or "price_from" not in item:
                        raise ValueError("هر محصول باید حداقل id و price_from داشته باشد.")
                self.context.config.save_catalog(payload)
            except Exception as exc:
                self._html(400, self._page_prices("", f"ذخیره ناموفق: {exc}"))
                return
            self._html(200, self._page_prices("لیست قیمت ذخیره شد.", ""))
            return

        if path == "/admin/faq":
            try:
                raw_body = self._read_body_text()
                payload = json.loads(raw_body) if raw_body.strip() else {}
                items = payload.get("items")
                if not isinstance(items, list):
                    raise ValueError("کلید items باید یک لیست باشد.")
                for item in items:
                    if not isinstance(item, dict) or "id" not in item or "keywords" not in item:
                        raise ValueError("هر آیتم باید id و keywords داشته باشد.")
                self.context.config.save_faq(payload)
            except Exception as exc:
                self._html(400, self._page_faq("", f"ذخیره ناموفق: {exc}"))
                return
            self._html(200, self._page_faq("سؤالات متداول ذخیره شد.", ""))
            return

        if path == "/admin/test-reply":
            form = self._read_json()
            text = str(form.get("text") or "")
            self._html(200, self._page_test(text, self._simulate(text)))
            return

        self._send(404, "یافت نشد.".encode("utf-8"), "text/plain; charset=utf-8")

    # ------------------------------------------------------------- شبیه‌سازی
    def _simulate(self, text: str) -> dict[str, Any]:
        """اجرای موتور قانون‌محور روی یک متن نمونه، بدون ارسال به دیوار."""
        engine = PricingEngine(self.context.config)
        from .storage import Session

        session = Session(conversation_id="__simulation__")
        decision = engine.decide(text, session)
        return {
            "rule_id": decision.rule_id,
            "text": decision.text,
            "product": decision.product.title if decision.product else None,
            "faq": decision.faq_id,
            "handoff": decision.handoff,
            "buttons": bool(decision.needs_buttons),
            "debug": decision.debug,
        }

    # ------------------------------------------------------------- templates
    def _shell(self, active: str, title: str, body: str) -> str:
        def nav(href: str, label: str, key: str) -> str:
            cls = ' class="active"' if key == active else ""
            return f'<a href="{href}"{cls}>{label}</a>'

        return f"""<!DOCTYPE html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(title)} | پنل ربات فرش‌یار</title>
<link rel="stylesheet" href="/static/app.css">
</head><body>
<header>
  <h1>پنل مدیریت ربات پاسخ‌گوی خودکار فرش‌یار</h1>
  <div class="sub">ربات پاسخ‌گوی آگهی‌های دیوار — بر پایهٔ API رسمی کنار</div>
</header>
<nav>
  {nav('/admin','داشبورد','dashboard')}
  {nav('/admin/prices','قیمت‌ها','prices')}
  {nav('/admin/faq','سؤالات متداول','faq')}
  {nav('/admin/settings','تنظیمات','settings')}
  {nav('/admin/conversations','مکالمات','conversations')}
  {nav('/admin/test','تست پاسخ','test')}
</nav>
<main>{body}</main>
</body></html>"""

    def _flash(self, flash: str, error: str) -> str:
        out = ""
        if flash:
            out += f'<div class="flash">{_esc(flash)}</div>'
        if error:
            out += f'<div class="flash err">{_esc(error)}</div>'
        return out

    def _page_dashboard(self, flash: str, error: str) -> str:
        summary = self.context.storage.summary()
        breakdown = self.context.storage.product_interest_breakdown()
        recent = self.context.storage.recent_conversations(limit=10)
        daily = self.context.storage.daily_counts(14)

        cards = f"""
        <div class="cards">
          <div class="card"><div class="k">تعداد مشتریان / مکالمات</div><div class="v">{summary['conversations']}</div></div>
          <div class="card"><div class="k">مکالمات امروز</div><div class="v">{summary['today_conversations']}</div></div>
          <div class="card"><div class="k">پیام‌های دریافتی</div><div class="v">{summary['incoming_messages']}</div></div>
          <div class="card"><div class="k">پاسخ‌های ارسالی</div><div class="v">{summary['outgoing_messages']}</div></div>
          <div class="card"><div class="k">خطای ارسال</div><div class="v">{summary['send_errors']}</div></div>
          <div class="card"><div class="k">درخواست کارشناس</div><div class="v">{summary['handoffs']}</div></div>
        </div>"""

        rows = "".join(
            f"<tr><td>{_esc(r['product'])}</td><td>{_esc(r['c'])}</td></tr>" for r in breakdown
        ) or '<tr><td colspan="2">هنوز داده‌ای ثبت نشده است.</td></tr>'
        interest_table = f"""
        <h3>نوع فرش موردعلاقهٔ مشتریان</h3>
        <table><thead><tr><th>محصول</th><th>تعداد مشتری</th></tr></thead><tbody>{rows}</tbody></table>"""

        recent_rows = "".join(
            "<tr>"
            f"<td><a href=\"/admin/conversation?id={_esc(r['conversation_id'])}\">{_esc(r['conversation_id'][:12])}…</a></td>"
            f"<td>{_esc(r.get('interested_product'))}</td>"
            f"<td>{_esc(r.get('interested_shane'))}</td>"
            f"<td>{_esc(r.get('interested_size_m'))}</td>"
            f"<td>{_esc(r.get('message_count'))}</td>"
            f"<td>{_esc(r.get('reply_count'))}</td>"
            f"<td>{_esc(r.get('last_message_at'))}</td>"
            "</tr>"
            for r in recent
        ) or '<tr><td colspan="7">مکالمه‌ای ثبت نشده است.</td></tr>'
        recent_table = f"""
        <h3>آخرین مکالمات</h3>
        <table><thead><tr><th>شناسهٔ مکالمه</th><th>فرش موردعلاقه</th><th>شانه</th>
        <th>متراژ</th><th>پیام</th><th>پاسخ</th><th>آخرین پیام</th></tr></thead>
        <tbody>{recent_rows}</tbody></table>"""

        daily_rows = "".join(
            f"<tr><td>{_esc(d['day'])}</td><td>{_esc(d['c'])}</td></tr>" for d in daily
        ) or '<tr><td colspan="2">داده‌ای نیست.</td></tr>'
        daily_table = f"""
        <h3>مکالمات روزانه</h3>
        <table><thead><tr><th>تاریخ</th><th>تعداد مکالمه</th></tr></thead><tbody>{daily_rows}</tbody></table>"""

        body = self._flash(flash, error) + cards + recent_table + "<br>" + interest_table + "<br>" + daily_table
        return self._shell("dashboard", "داشبورد", body)

    def _page_prices(self, flash: str, error: str) -> str:
        raw = json.dumps(self.context.config.raw_catalog(), ensure_ascii=False, indent=2)
        body = self._flash(flash, error) + f"""
        <h3>لیست قیمت‌ها و محصولات</h3>
        <div class="hint">
          قیمت‌ها فقط از همین‌جا خوانده می‌شوند؛ برای تغییر قیمت نیازی به تغییر کد نیست.<br>
          • <b>title</b>: عنوانی که در پیام به مشتری نشان داده می‌شود &nbsp;|&nbsp;
            <b>aliases</b>: عبارت‌هایی که مشتری ممکن است بنویسد<br>
          • <b>match.shane</b>: شانه (تراکم) و <b>match.size_m</b>: متراژ — برای بی‌اهمیت بودن <code>null</code> بگذارید<br>
          • <b>price_from</b> و <b>price_to</b>: بازهٔ قیمت به تومان &nbsp;|&nbsp;
            <b>tags</b>: برچسب <code>discount</code> برای محصولات حراجی<br>
          • <b>priority</b>: عدد بزرگ‌تر = اولویت بالاتر &nbsp;|&nbsp; <b>active</b>: <code>false</code> برای غیرفعال کردن
        </div>
        <form method="post" action="/admin/prices">
          <textarea name="payload">{_esc(raw)}</textarea>
          <button type="submit">ذخیرهٔ لیست قیمت</button>
        </form>"""
        return self._shell("prices", "قیمت‌ها", body)

    def _page_faq(self, flash: str, error: str) -> str:
        raw = json.dumps(self.context.config.raw_faq(), ensure_ascii=False, indent=2)
        body = self._flash(flash, error) + f"""
        <h3>سؤالات متداول و پاسخ‌های از پیش تعریف‌شده</h3>
        <div class="hint">
          هر آیتم شامل <b>id</b>، <b>title</b>، <b>keywords</b> (کلیدواژه‌هایی که در پیام مشتری جست‌وجو می‌شوند)
          و <b>response</b> (متن پاسخ) است. برای افزودن سؤال جدید یک آیتم کپی کنید.
        </div>
        <form method="post" action="/admin/faq">
          <textarea name="payload">{_esc(raw)}</textarea>
          <button type="submit">ذخیرهٔ سؤالات متداول</button>
        </form>"""
        return self._shell("faq", "سؤالات متداول", body)

    def _page_settings(self, flash: str, error: str) -> str:
        raw = json.dumps(self.context.config.raw_settings(), ensure_ascii=False, indent=2)
        body = self._flash(flash, error) + f"""
        <h3>تنظیمات کلی، متن پاسخ‌ها و لینک سایت</h3>
        <div class="hint">
          موارد مهم: <b>site_url</b> (لینک سایت فرش‌یار)، <b>welcome_message</b> (پیام خوشامدگویی)،
          <b>price_template</b> (قالب پیام قیمت)، <b>fallback_message</b> (پاسخ سؤال خارج از اطلاعات تعریف‌شده) و
          <b>button_labels</b> (متن دکمه‌ها).<br>
          متغیرهای قابل استفاده در متن‌ها: <code>{{site_url}}</code>، <code>{{shop_name}}</code>،
          <code>{{phone}}</code>، <code>{{title}}</code>، <code>{{price_from}}</code>، <code>{{price_to}}</code>،
          <code>{{note}}</code>
        </div>
        <form method="post" action="/admin/settings">
          <textarea name="payload">{_esc(raw)}</textarea>
          <button type="submit">ذخیرهٔ تنظیمات</button>
        </form>"""
        return self._shell("settings", "تنظیمات", body)

    def _page_conversations(self, flash: str, error: str) -> str:
        rows = "".join(
            "<tr>"
            f"<td><a href=\"/admin/conversation?id={_esc(r['conversation_id'])}\">{_esc(r['conversation_id'][:16])}…</a></td>"
            f"<td>{_esc(r.get('user_id'))}</td>"
            f"<td>{_esc(r.get('post_token'))}</td>"
            f"<td>{_esc(r.get('interested_product'))}</td>"
            f"<td>{_esc(r.get('interested_shane') or '-')}</td>"
            f"<td>{_esc(r.get('interested_size_m') or '-')}</td>"
            f"<td>{_esc(r.get('message_count'))}</td>"
            f"<td>{_esc(r.get('first_seen_at'))}</td>"
            f"<td>{'بله' if r.get('handoff_requested') else 'خیر'}</td>"
            "</tr>"
            for r in self.context.storage.recent_conversations(limit=100)
        ) or '<tr><td colspan="9">مکالمه‌ای ثبت نشده است.</td></tr>'
        body = self._flash(flash, error) + f"""
        <h3>گزارش مکالمات و مشتریان</h3>
        <div class="hint">تاریخ‌ها بر اساس ساعت تهران ثبت می‌شوند. ستون «کارشناس» یعنی مشتری درخواست ارتباط با اپراتور داده است.</div>
        <table><thead><tr><th>شناسهٔ مکالمه</th><th>کاربر</th><th>آگهی</th><th>فرش موردعلاقه</th>
        <th>شانه</th><th>متراژ</th><th>پیام</th><th>تاریخ شروع</th><th>کارشناس</th></tr></thead>
        <tbody>{rows}</tbody></table>"""
        return self._shell("conversations", "مکالمات", body)

    def _page_conversation(self, conversation_id: str, flash: str, error: str) -> str:
        if not conversation_id:
            return self._shell("conversations", "مکالمه", "<div class='flash err'>شناسهٔ مکالمه ارسال نشده است.</div>")
        messages = self.context.storage.conversation_messages(conversation_id, limit=200)
        bubbles = "".join(
            f'<div class="msg {"in" if m["direction"] == "in" else "out"}">'
            f'<span class="m">{_esc(m.get("created_at"))} — '
            f'{"مشتری" if m["direction"] == "in" else "ربات"}</span>'
            f'{_esc(m.get("text"))}</div>'
            for m in messages
        ) or "<div class='hint'>پیامی ثبت نشده است.</div>"
        body = f"""
        <h3>مکالمه {_esc(conversation_id)}</h3>
        <div class="hint"><a href="/admin/conversations">بازگشت به فهرست مکالمات</a></div>
        {bubbles}"""
        return self._shell("conversations", "مکالمه", body)

    def _page_test(self, text: str, result: dict[str, Any] | None) -> str:
        result_html = ""
        if result is not None:
            debug = json.dumps(result.get("debug") or {}, ensure_ascii=False)
            result_html = f"""
            <div class="flash">
              <b>قانون انتخاب‌شده:</b> {_esc(result.get('rule_id'))}<br>
              <b>محصول:</b> {_esc(result.get('product') or '—')} &nbsp;|&nbsp;
              <b>سؤال متداول:</b> {_esc(result.get('faq') or '—')} &nbsp;|&nbsp;
              <b>دکمه دارد:</b> {'بله' if result.get('buttons') else 'خیر'} &nbsp;|&nbsp;
              <b>ارجاع به کارشناس:</b> {'بله' if result.get('handoff') else 'خیر'}<br>
              <span class="badge">{_esc(debug)}</span>
            </div>
            <div class="msg out">{_esc(result.get('text'))}</div>"""
        body = f"""
        <h3>تست موتور پاسخ‌گویی</h3>
        <div class="hint">
          متن پیام مشتری را وارد کنید تا پاسخ ربات و قانون انتخاب‌شده را ببینید.
          این تست چیزی به دیوار ارسال نمی‌کند و در آمار ثبت نمی‌شود.
        </div>
        <form method="post" action="/admin/test-reply">
          <input type="text" name="text" value="{_esc(text)}" placeholder="مثلاً: قیمت فرش ۷۰۰ شانه چنده؟">
          <button type="submit">پردازش پیام</button>
        </form>
        <br>{result_html}"""
        return self._shell("test", "تست پاسخ", body)


class BotHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], context: AppContext) -> None:
        self.context = context
        handler = type("BoundHandler", (Handler,), {"context": context})
        super().__init__(address, handler)


def build_server(config: BotConfig, storage: Storage, bot: BotService, host: str, port: int) -> BotHTTPServer:
    context = AppContext(config, storage, bot)
    return BotHTTPServer((host, port), context)
