"""بارگذاری و ذخیره تنظیمات، لیست قیمت و سؤالات متداول.

همه چیز از پوشه ``config/`` خوانده می‌شود تا کارفرما بتواند بدون تغییر کد،
قیمت‌ها و متن پاسخ‌ها را عوض کند. مقادیر حساس (کلید API) از متغیرهای محیطی
یا فایل ``.env`` خوانده می‌شوند.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _as_int(value: Any, default: int = 0) -> int:
    """تبدیل امن مقدار به عدد صحیح (مقادیر متنی یا None خطا نمی‌دهند)."""
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip().replace(",", "").replace("٬", "")
    if not text:
        return default
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return default


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"


class ConfigError(RuntimeError):
    """خطای پیکربندی که باید به کاربر نشان داده شود."""


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"فایل پیکربندی پیدا نشد: {path}")
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"فایل {path.name} یک JSON معتبر نیست: {exc}") from exc


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    tmp.replace(path)


def load_env_file(path: Path | None = None) -> dict[str, str]:
    """خواندن سادهٔ فایل ``.env`` (بدون وابستگی خارجی).

    متغیرهایی که از قبل در محیط سیستم تعریف شده‌اند، اولویت دارند.
    """
    path = path or (PROJECT_ROOT / ".env")
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


@dataclass
class Secrets:
    """مقادیر حساس که نباید در فایل‌های config ذخیره شوند."""

    api_key: str = ""
    webhook_auth_key: str = ""
    app_slug: str = ""
    oauth_client_secret: str = ""
    access_token: str = ""
    admin_user: str = "admin"
    admin_password: str = "change-me"
    host: str = "127.0.0.1"
    port: int = 8080
    api_base_url: str = "https://open-api.divar.ir"
    legacy_api_base_url: str = "https://api.divar.ir"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Secrets":
        merged = dict(load_env_file())
        merged.update({k: v for k, v in os.environ.items() if k.startswith("FARSHYAR_")})
        if env:
            merged.update(env)

        def get(key: str, default: str = "") -> str:
            return merged.get(f"FARSHYAR_{key}", default)

        return cls(
            api_key=get("API_KEY"),
            webhook_auth_key=get("WEBHOOK_AUTH_KEY"),
            app_slug=get("APP_SLUG"),
            oauth_client_secret=get("OAUTH_CLIENT_SECRET"),
            access_token=get("ACCESS_TOKEN"),
            admin_user=get("ADMIN_USER", "admin"),
            admin_password=get("ADMIN_PASSWORD", "change-me"),
            host=get("HOST", "127.0.0.1"),
            port=int(get("PORT", "8080") or 8080),
            api_base_url=get("API_BASE_URL", "https://open-api.divar.ir").rstrip("/"),
            legacy_api_base_url=get("LEGACY_API_BASE_URL", "https://api.divar.ir").rstrip("/"),
        )

    def validate_for_live(self) -> list[str]:
        """خطاهایی که مانع کار واقعی با API دیوار می‌شوند."""
        problems: list[str] = []
        if not self.api_key:
            problems.append("FARSHYAR_API_KEY تعریف نشده است (کلید API پنل کنار).")
        if not self.webhook_auth_key:
            problems.append("FARSHYAR_WEBHOOK_AUTH_KEY تعریف نشده است (کلید شناسایی وب‌هوک).")
        if not self.app_slug:
            problems.append("FARSHYAR_APP_SLUG تعریف نشده است (نامک برنامه در پنل کنار).")
        return problems


#: مقادیر پیش‌فرض متن‌ها.
#:
#: اگر مدیری کلیدی را از فایل تنظیمات حذف کند (یا فایل ناقص ذخیره شود)، ربات
#: نباید پیام خالی برای مشتری بفرستد. این مقادیر جایگزین می‌شوند.
DEFAULT_SETTINGS: dict[str, Any] = {
    "site_url": "",
    "shop_name": "",
    "phone": "",
    "welcome_message": (
        "سلام و وقت بخیر 🌹\nبه {shop_name} خوش آمدید.\n"
        "لطفاً سؤال‌تان را بفرمایید؛ در خدمتیم."
    ),
    "menu_hint": "برای راهنمایی سریع، یکی از گزینه‌های زیر را انتخاب کنید 👇",
    "price_prompt": (
        "لطفاً مدل موردنظرتان را بفرمایید؛ مثلاً «۷۰۰ شانه»، «۱۲۰۰ شانه» "
        "یا «۹ متری»."
    ),
    "price_template": (
        "قیمت {title}:\nبازه قیمت: از {price_from} تا {price_to} تومان\n{note}"
        "\n\nتصاویر و مشخصات کامل:\n{site_url}"
    ),
    "price_template_single": (
        "قیمت {title}:\nقیمت: {price_from} تومان\n{note}\n\nمشخصات کامل:\n{site_url}"
    ),
    "fallback_message": (
        "این مورد را در اطلاعات تعریف‌شده پیدا نکردم. برای مشاهدهٔ کامل محصولات، "
        "تصاویر و قیمت‌ها به سایت ما مراجعه کنید:\n{site_url}"
    ),
    "agent_handoff_message": "سؤال شما را به کارشناس فروش ارجاع دادم؛ به‌زودی پاسخ می‌دهند 🙏",
    "after_hours_message": (
        "در حال حاضر خارج از ساعت کاری هستیم. در اولین فرصت پاسخ می‌دهیم.\n{site_url}"
    ),
    "unknown_media_message": "لطفاً درخواست‌تان را به‌صورت متن بفرستید تا دقیق‌تر راهنمایی کنیم 🙏",
    #: سقف طول پیام ارسالی به دیوار. متن بلندتر بریده می‌شود.
    "max_message_chars": 1000,
}


# جای‌گذارهای مجاز در متن‌های قابل ویرایش توسط مدیر
PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def safe_format(template: str, context: dict[str, Any]) -> str:
    """جایگزینی امن متغیرها در متنی که مدیر می‌تواند ویرایش کند.

    برخلاف ``str.format``، این تابع هرگز استثنا نمی‌دهد: آکولاد تنها، آکولاد
    بستهٔ بی‌جفت، یا نام متغیر ناشناخته همگی دست‌نخورده باقی می‌مانند.

    دلیل: متن‌ها از پنل مدیریت ویرایش می‌شوند. اگر مدیر اشتباهی یک ``{`` در
    متن بگذارد، ``str.format`` خطای ``ValueError`` می‌دهد و کل ربات از کار
    می‌افتد — دقیقاً همان چیزی که نباید در یک سرویس ۲۴ ساعته رخ دهد.
    """
    if not template:
        return ""
    text = str(template)

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in context:
            return str(context[key])
        return match.group(0)

    return PLACEHOLDER_RE.sub(replace, text)


@dataclass
class Settings:
    """تنظیمات متنی و رفتاری ربات (قابل ویرایش از پنل مدیریت)."""

    raw: dict[str, Any] = field(default_factory=dict)
    path: Path = field(default_factory=lambda: CONFIG_DIR / "settings.json")

    def get(self, key: str, default: Any = None) -> Any:
        """خواندن یک کلید با احتساب مقدار پیش‌فرض.

        اگر کلید در فایل نباشد یا مقدارش خالی باشد، پیش‌فرض ایمن برگردانده
        می‌شود تا ربات هرگز پیام خالی نفرستد.
        """
        value = self.raw.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            if key in DEFAULT_SETTINGS:
                return DEFAULT_SETTINGS[key]
            return default
        return value

    def get_int(self, key: str, default: int) -> int:
        try:
            return int(self.get(key, default))
        except (TypeError, ValueError):
            return int(DEFAULT_SETTINGS.get(key, default) or default)

    @property
    def max_message_chars(self) -> int:
        value = self.get_int("max_message_chars", 1000)
        # سقف منطقی: نه صفر، نه بی‌نهایت
        return max(200, min(value, 4000))

    @property
    def site_url(self) -> str:
        return str(self.raw.get("site_url", "")).strip()

    @property
    def shop_name(self) -> str:
        return str(self.raw.get("shop_name", "")).strip()

    def render(self, key: str, **extra: Any) -> str:
        """متن یک کلید را با متغیرهای سراسری رندر می‌کند.

        اگر کلید حذف شده باشد، مقدار پیش‌فرض استفاده می‌شود تا هرگز متن خالی
        برای مشتری ارسال نشود.
        """
        template = self.get(key, DEFAULT_SETTINGS.get(key, ""))
        context = {
            "site_url": self.site_url,
            "shop_name": self.shop_name,
            "phone": str(self.raw.get("phone", "")),
        }
        context.update(extra)
        return safe_format(template, context)

    def business_hours_active(self, now_minutes: int) -> bool:
        cfg = self.raw.get("business_hours") or {}
        if not cfg.get("enabled"):
            return True
        try:
            start_h, start_m = (int(x) for x in str(cfg.get("start", "00:00")).split(":"))
            end_h, end_m = (int(x) for x in str(cfg.get("end", "23:59")).split(":"))
        except ValueError:
            return True
        start = start_h * 60 + start_m
        end = end_h * 60 + end_m
        if start <= end:
            return start <= now_minutes <= end
        return now_minutes >= start or now_minutes <= end


@dataclass
class FaqItem:
    id: str
    title: str
    keywords: list[str]
    response: str
    first_only: bool = False


@dataclass
class Faq:
    items: list[FaqItem] = field(default_factory=list)
    path: Path = field(default_factory=lambda: CONFIG_DIR / "faq.json")

    @classmethod
    def from_dict(cls, payload: dict[str, Any], path: Path) -> "Faq":
        items: list[FaqItem] = []
        for raw in payload.get("items", []):
            items.append(
                FaqItem(
                    id=str(raw.get("id", "")),
                    title=str(raw.get("title", "")),
                    keywords=[str(k) for k in raw.get("keywords", [])],
                    response=str(raw.get("response", "")),
                    first_only=bool(raw.get("first", False)),
                )
            )
        return cls(items=items, path=path)


@dataclass
class Product:
    id: str
    title: str
    aliases: list[str]
    price_from: int
    price_to: int
    note: str = ""
    tags: list[str] = field(default_factory=list)
    priority: int = 0
    active: bool = True
    shane: int | None = None
    size_m: int | None = None

    def price_text(self) -> str:
        from .normalizer import format_toman_fa

        if self.price_from == self.price_to:
            return format_toman_fa(self.price_from)
        return f"{format_toman_fa(self.price_from)} تا {format_toman_fa(self.price_to)}"


@dataclass
class Catalog:
    products: list[Product] = field(default_factory=list)
    path: Path = field(default_factory=lambda: CONFIG_DIR / "products.json")

    @classmethod
    def from_dict(cls, payload: dict[str, Any], path: Path) -> "Catalog":
        products: list[Product] = []
        for raw in payload.get("products", []):
            match = raw.get("match") or {}
            price_from = _as_int(raw.get("price_from"), 0)
            price_to = _as_int(raw.get("price_to"), price_from)

            # پاک‌سازی قیمت نامعتبر: اگر بازه معکوس بود جابه‌جا می‌شود و اگر
            # مقدار منفی بود، محصول غیرفعال می‌شود تا ربات قیمت بی‌معنا
            # (مثلاً «از ۹ میلیون تا ۱ میلیون») به مشتری اعلام نکند.
            invalid = price_from < 0 or price_to < 0
            if price_from < 0:
                price_from = 0
            if price_to < 0:
                price_to = 0
            if price_to < price_from:
                price_from, price_to = price_to, price_from
            if price_from == 0 and price_to == 0:
                invalid = True

            active = bool(raw.get("active", True)) and not invalid
            if invalid:
                logger.warning(
                    "محصول «%s» قیمت نامعتبر دارد و غیرفعال شد (from=%s to=%s).",
                    raw.get("id", "?"),
                    raw.get("price_from"),
                    raw.get("price_to"),
                )

            products.append(
                Product(
                    id=str(raw.get("id", "")),
                    title=str(raw.get("title", "")),
                    aliases=[str(a) for a in raw.get("aliases", [])],
                    price_from=price_from,
                    price_to=price_to,
                    note=str(raw.get("note", "")),
                    tags=[str(t) for t in raw.get("tags", [])],
                    priority=_as_int(raw.get("priority"), 0),
                    active=active,
                    shane=match.get("shane"),
                    size_m=match.get("size_m"),
                )
            )
        return cls(products=products, path=path)

    def active_products(self) -> list[Product]:
        return [p for p in self.products if p.active]


class BotConfig:
    """نگه‌دارندهٔ سراسری پیکربندی؛ قابل بارگذاری مجدد در زمان اجرا."""

    def __init__(
        self,
        secrets: Secrets | None = None,
        config_dir: Path | None = None,
    ) -> None:
        self.config_dir = config_dir or CONFIG_DIR
        self.secrets = secrets or Secrets.from_env()
        self._lock = threading.RLock()
        self._mtimes_snapshot: tuple[float, float, float] | None = None
        self.settings = Settings()
        self.faq = Faq()
        self.catalog = Catalog()
        self.reload()

    # ------------------------------------------------------------------ paths
    @property
    def settings_path(self) -> Path:
        return self.config_dir / "settings.json"

    @property
    def faq_path(self) -> Path:
        return self.config_dir / "faq.json"

    @property
    def catalog_path(self) -> Path:
        return self.config_dir / "products.json"

    # ------------------------------------------------------------------- load
    def _mtimes(self) -> tuple[float, float, float]:
        stamps = []
        for path in (self.settings_path, self.faq_path, self.catalog_path):
            try:
                stamps.append(path.stat().st_mtime)
            except OSError:
                stamps.append(0.0)
        return tuple(stamps)  # type: ignore[return-value]

    def reload(self) -> None:
        with self._lock:
            settings_path = self.settings_path
            raw_settings = _read_json(settings_path)
            self.settings = Settings(raw=raw_settings, path=settings_path)

            faq_path = self.faq_path
            self.faq = Faq.from_dict(_read_json(faq_path), faq_path)

            catalog_path = self.catalog_path
            self.catalog = Catalog.from_dict(_read_json(catalog_path), catalog_path)

            self._mtimes_snapshot = self._mtimes()

    def reload_if_changed(self) -> bool:
        """بارگذاری مجدد در صورت تغییر فایل‌های پیکربندی.

        مدیر ممکن است فایل‌ها را مستقیم با ویرایشگر یا SFTP تغییر دهد، نه از
        پنل. بدون این بررسی، تغییرات فقط پس از ری‌استارت اعمال می‌شد و با
        مستندات هم‌خوان نبود.

        خروجی: True اگر بارگذاری مجدد انجام شد.
        """
        current = self._mtimes()
        if current == getattr(self, "_mtimes_snapshot", None):
            return False
        try:
            self.reload()
        except ConfigError as exc:
            # فایل نیمه‌نوشته یا خراب: پیکربندی قبلی دست‌نخورده می‌ماند تا
            # سرویس ۲۴ ساعته از کار نیفتد.
            logger.error("بارگذاری مجدد پیکربندی ناموفق بود؛ نسخهٔ قبلی حفظ شد: %s", exc)
            self._mtimes_snapshot = current
            return False
        logger.info("پیکربندی از فایل به‌روزرسانی شد.")
        return True

    # ------------------------------------------------------------------- save
    def raw_settings(self) -> dict[str, Any]:
        return self.settings.raw

    def raw_faq(self) -> dict[str, Any]:
        return _read_json(self.faq_path)

    def raw_catalog(self) -> dict[str, Any]:
        return _read_json(self.catalog_path)

    def save_settings(self, raw: dict[str, Any]) -> None:
        with self._lock:
            _write_json(self.settings_path, raw)
            self.reload()

    def save_faq(self, payload: dict[str, Any]) -> None:
        with self._lock:
            _write_json(self.faq_path, payload)
            self.reload()

    def save_catalog(self, payload: dict[str, Any]) -> None:
        with self._lock:
            _write_json(self.catalog_path, payload)
            self.reload()
