"""کلاینت API رسمی «کنار دیوار».

این کلاینت فقط از روش‌های رسمی مستندشده استفاده می‌کند و هیچ روش غیررسمی،
اسکرپینگ یا دور زدن محدودیت ندارد (طبق شرط صریح کارفرما).

مسیرهای رسمی استفاده‌شده:

۱) ارسال پیام به مکالمهٔ چت‌بات (بدون نیاز به توکن کاربر):
   ``POST https://open-api.divar.ir/v1/open-platform/chat/bot/conversations/{conversation_id}/messages``
   هدرها: ``X-Api-Key`` و ``Content-Type: application/json``

۲) دریافت پیام‌های کاربر: از طریق «آدرس ارسال رویدادها» (وب‌هوک) که در پنل
   کنار تنظیم می‌شود و کنار دیوار رویداد ``NEW_CHATBOT_MESSAGE`` را به آن
   ارسال می‌کند. نیازی به polling نیست.

۳) ارسال پیام مستقیم به کاربر (اختیاری، نیازمند OAuth):
   ``POST /v1/open-platform/chat/bot/users/{user_id}/messages``
   هدرها: ``X-Api-Key`` + ``Authorization: Bearer {access_token}``

۴) ثبت اشتراک رویداد (اختیاری، برای چت‌های عادی آگهی):
   ``POST /v1/open-platform/events/subscriptions``
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 20
MAX_RETRIES = 3


class KenarError(RuntimeError):
    """خطای عمومی ارتباط با کنار دیوار."""


class KenarAuthError(KenarError):
    """کلید API نامعتبر است یا دسترسی لازم وجود ندارد (۴۰۱/۴۰۳)."""


class KenarRateLimitError(KenarError):
    """عبور از محدودیت نرخ درخواست (۴۲۹)."""

    def __init__(self, message: str, retry_after: int = 30) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@dataclass
class KenarResponse:
    status: int
    body: Any = None
    raw: str = ""
    headers: dict[str, str] = field(default_factory=dict)


class KenarClient:
    """ارتباط با API رسمی کنار دیوار."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://open-api.divar.ir",
        legacy_base_url: str = "https://api.divar.ir",
        access_token: str = "",
        timeout: int = DEFAULT_TIMEOUT,
        max_retries: int = MAX_RETRIES,
        sleep_fn=time.sleep,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "").rstrip("/")
        self.legacy_base_url = (legacy_base_url or "").rstrip("/")
        self.access_token = (access_token or "").strip()
        self.timeout = timeout
        self.max_retries = max_retries
        self._sleep = sleep_fn

    # ------------------------------------------------------------- plumbing
    def _request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        payload: dict[str, Any] | None = None,
        retry: bool = True,
    ) -> KenarResponse:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        request_headers = {"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"}
        if headers:
            request_headers.update(headers)

        last_error: Exception | None = None
        attempts = self.max_retries if retry else 1

        for attempt in range(1, attempts + 1):
            req = urllib.request.Request(url, data=body, headers=request_headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                    parsed: Any = None
                    if raw.strip():
                        try:
                            parsed = json.loads(raw)
                        except json.JSONDecodeError:
                            parsed = raw
                    return KenarResponse(
                        status=resp.status,
                        body=parsed,
                        raw=raw,
                        headers=dict(resp.headers.items()),
                    )
            except urllib.error.HTTPError as exc:
                # بدنهٔ خطا خوانده و سپس اتصال بسته می‌شود تا منبع آزاد شود.
                try:
                    raw = exc.read().decode("utf-8", errors="replace")
                except Exception:  # pragma: no cover - بدنهٔ خطا همیشه خوانا نیست
                    raw = ""
                finally:
                    try:
                        exc.close()
                    except Exception:  # pragma: no cover
                        pass
                status = exc.code

                if status == 429:
                    retry_after = 30
                    try:
                        retry_after = int(exc.headers.get("Retry-After", "30"))
                    except (TypeError, ValueError):
                        retry_after = 30
                    last_error = KenarRateLimitError(
                        f"محدودیت نرخ درخواست کنار دیوار (۴۲۹). تلاش مجدد پس از {retry_after} ثانیه.",
                        retry_after=retry_after,
                    )
                    if attempt < attempts:
                        self._sleep(min(retry_after, 60))
                        continue
                    raise last_error

                if status in (401, 403):
                    raise KenarAuthError(
                        f"دسترسی رد شد ({status}). کلید API یا دسترسی‌های آن را بررسی کنید. پاسخ: {raw[:300]}"
                    )

                if 500 <= status < 600 and attempt < attempts:
                    last_error = KenarError(f"خطای سرور دیوار ({status}): {raw[:200]}")
                    self._sleep(1.5 * attempt)
                    continue

                raise KenarError(f"خطای HTTP {status} از کنار دیوار: {raw[:400]}")

            except urllib.error.URLError as exc:
                last_error = KenarError(f"عدم دسترسی به شبکه/کنار دیوار: {exc.reason}")
                if attempt < attempts:
                    self._sleep(1.5 * attempt)
                    continue
                raise last_error
            except TimeoutError as exc:  # pragma: no cover
                last_error = KenarError(f"اتمام زمان انتظار پاسخ کنار دیوار: {exc}")
                if attempt < attempts:
                    self._sleep(1.5 * attempt)
                    continue
                raise last_error

        raise last_error or KenarError("درخواست به کنار دیوار ناموفق بود.")

    def _auth_headers(self, *, with_access_token: bool = False) -> dict[str, str]:
        if not self.api_key:
            raise KenarAuthError("کلید API تعریف نشده است (FARSHYAR_API_KEY).")
        headers = {"X-Api-Key": self.api_key, "x-api-key": self.api_key}
        if with_access_token:
            if not self.access_token:
                raise KenarAuthError("برای این عملیات به access_token نیاز است.")
            headers["Authorization"] = f"Bearer {self.access_token}"
        return headers

    # ---------------------------------------------------- ارسال پیام (چت‌بات)
    # مسیر رسمی مستندشده در پنل کنار:
    #   /v1/open-platform/chat/bot/conversations/{conversation_id}/messages
    # مسیر آزمایشی که در برخی نمونه‌های عمومی دیده می‌شود:
    #   /experimental/open-platform/chat/bot/conversations/{conversation_id}/messages
    # ابزار verify_kenar.py هر دو را امتحان می‌کند تا مسیر فعال مشخص شود.
    BOT_PATHS = (
        "/v1/open-platform/chat/bot/conversations/{conversation_id}/messages",
        "/experimental/open-platform/chat/bot/conversations/{conversation_id}/messages",
    )

    def send_bot_message(
        self,
        conversation_id: str,
        text: str,
        *,
        buttons: dict[str, Any] | None = None,
        msg_type: str = "TEXT",
        path_template: str | None = None,
    ) -> KenarResponse:
        """ارسال پیام متنی در مکالمهٔ چت‌بات.

        طبق مستندات رسمی کنار، این مسیر با ``X-Api-Key`` کار می‌کند. اگر
        ``access_token`` هم در دسترس باشد، به‌صورت خودکار هدر ``Authorization``
        نیز ارسال می‌شود (چون تعریف OpenAPI رسمی این اسکوپ را الزامی دانسته است).
        """
        template = path_template or self.BOT_PATHS[0]
        url = f"{self.base_url}{template.format(conversation_id=conversation_id)}"
        payload: dict[str, Any] = {"type": msg_type, "text_message": text}
        if buttons:
            payload["buttons"] = buttons
        headers = {"X-Api-Key": self.api_key, "x-api-key": self.api_key}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        return self._request("POST", url, headers=headers, payload=payload)

    def send_bot_message_to_user(
        self,
        user_id: str,
        text: str,
        *,
        buttons: dict[str, Any] | None = None,
    ) -> KenarResponse:
        """ارسال پیام مستقیم به کاربر (نیازمند OAuth و اسکوپ CHAT_BOT_USER_MESSAGE_SEND)."""
        url = f"{self.base_url}/v1/open-platform/chat/bot/users/{user_id}/messages"
        payload: dict[str, Any] = {"type": "TEXT", "text_message": text}
        if buttons:
            payload["buttons"] = buttons
        return self._request("POST", url, headers=self._auth_headers(with_access_token=True), payload=payload)

    def send_conversation_message(
        self,
        conversation_id: str,
        text: str,
        *,
        sender_buttons: dict[str, Any] | None = None,
        receiver_buttons: dict[str, Any] | None = None,
    ) -> KenarResponse:
        """ارسال پیام در چت عادی (v2) از طرف آگهی‌گذار (نیازمند access_token)."""
        url = f"{self.base_url}/v2/open-platform/conversations/{conversation_id}/messages"
        payload: dict[str, Any] = {"type": "TEXT", "message": text}
        if sender_buttons:
            payload["sender_buttons"] = sender_buttons
        if receiver_buttons:
            payload["receiver_buttons"] = receiver_buttons
        return self._request("POST", url, headers=self._auth_headers(with_access_token=True), payload=payload)

    # ------------------------------------------------------- رویدادها (وب‌هوک)
    def subscribe_event(
        self,
        event_type: str,
        *,
        event_resource_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> KenarResponse:
        """ثبت اشتراک رویداد (نیازمند دسترسی EVENTS_REGISTER_SUBSCRIPTION روی کلید API)."""
        url = f"{self.base_url}/v1/open-platform/events/subscriptions"
        payload: dict[str, Any] = {"event_type": event_type}
        if event_resource_id:
            payload["event_resource_id"] = event_resource_id
        if metadata:
            payload["metadata"] = metadata
        headers = {"X-Api-Key": self.api_key, "x-api-key": self.api_key}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        return self._request("POST", url, headers=headers, payload=payload)

    # ---------------------------------------------------------------- خواندن
    def get_conversation(self, conversation_id: str) -> KenarResponse:
        """دریافت اطلاعات یک مکالمه (برای تست اتصال و اعتبارسنجی دسترسی)."""
        url = f"{self.legacy_base_url}/v1/open-platform/chat/conversations/{conversation_id}"
        return self._request("GET", url, headers=self._auth_headers())

    # ------------------------------------------------------------ OAuth کمکی
    def exchange_code_for_token(self, code: str, *, app_slug: str, client_secret: str, redirect_uri: str) -> dict:
        """تبدیل کد احراز هویت به توکن دسترسی (مسیر رسمی احراز باز دیوار)."""
        url = f"{self.legacy_base_url}/v1/open-platform/oauth/access_token"
        payload = {
            "code": code,
            "client_id": app_slug,
            "client_secret": client_secret,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        response = self._request(
            "POST",
            url,
            headers={"x-api-key": self.api_key, "X-Api-Key": self.api_key},
            payload=payload,
            retry=False,
        )
        if isinstance(response.body, dict):
            return response.body
        return {"raw": response.raw}
