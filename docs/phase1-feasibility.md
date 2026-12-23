# فاز ۱ — بررسی امکان اتصال و ساخت نمونهٔ اولیه

پروژهٔ کارلنسر: «طراحی ربات پاسخ‌گوی خودکار برای آگهی‌های دیوار» — مجموعهٔ فرش‌یار (کاشان)

طبق «نکته مهم» آگهی، پیش از شروع پیاده‌سازی کامل، ابتدا باید **امکان دریافت و
ارسال پیام واقعی از طریق API رسمی سایتی مطرح بررسی و اثبات شود**. این سند
نتیجهٔ آن بررسی است.

---

## ۱. نتیجهٔ بررسی (خلاصه)

✅ **امکان‌پذیر است.** «کنار دیوار» (پلتفرم رسمی توسعه‌دهندگان دیوار) دو
قابلیت مورد نیاز پروژه را به‌صورت رسمی و مستند ارائه می‌دهد:

1. **دریافت پیام مشتری** از طریق Webhook روی «آدرس ارسال رویدادها»
   (رویداد `NEW_CHATBOT_MESSAGE`) — بدون نیاز به polling یا روش غیررسمی.
2. **ارسال پاسخ** از طریق
   `POST /v1/open-platform/chat/bot/conversations/{conversation_id}/messages`.

هیچ‌کدام از این دو نیازمند روش غیررسمی، اسکرپینگ، کوکی یا توکن کاربر
نیستند. پایهٔ کار یک «کلید API» است که از پنل کنار گرفته می‌شود.

---

## ۲. شواهد فنی

### ۲.۱ مستندات رسمی کنار دیوار

| موضوع | مرجع رسمی |
|---|---|
| چت‌بات: دریافت و ارسال پیام | `divar-ir/kenar-docs` → `docs/chat/chatbot_conversations.md` |
| رویدادها و وب‌هوک | `divar-ir/kenar-docs` → `docs/events/ReadMe.md` |
| نقاط تماس و `START_CHAT_BOT` | `divar-ir/kenar-docs` → `docs/flow/touchpoints.md` |
| تعریف OpenAPI (۵ مسیر چت) | `divar-ir/kenar-docs` → `static/openapi-v3.json` |
| کلید API | `divar-ir/kenar-docs` → `docs/management/api-keys.md` |
| اپلیکیشن رسمی نمونه | `github.com/divar-ir/kenar-boilerplate` |

### ۲.۲ مسیرهای رسمی استخراج‌شده از تعریف OpenAPI

| # | مسیر | متد | دسترسی کلید API | اسکوپ OAuth |
|---|---|---|---|---|
| ۱ | `/v1/open-platform/chat/bot/conversations/{conversation_id}/messages` | POST | `CHAT_BOT_SEND_MESSAGE` | `CHAT_BOT_USER_MESSAGE_SEND`* |
| ۲ | `/v1/open-platform/chat/bot/users/{user_id}/messages` | POST | `CHAT_BOT_SEND_MESSAGE` | `CHAT_BOT_USER_MESSAGE_SEND` |
| ۳ | `/v1/open-platform/chat/conversations/{conversation_id}` | GET | `CHAT_READ_CONVERSATION` | `CHAT_CONVERSATION_READ` |
| ۴ | `/v2/open-platform/conversations/{conversation_id}/messages` | POST | `CHAT_SEND_MESSAGE_OAUTH` | `CHAT_POST_CONVERSATIONS_MESSAGE_SEND` |
| ۵ | `/experimental/open-platform/chat/upload` | POST | `CHAT_UPLOAD_MEDIA` | — |

### ۲.۳ قالب رویداد دریافتی (وب‌هوک)

```http
POST https://<آدرس-شما>/webhook/kenar
Authorization: <کلید شناسایی تعریف‌شده در پنل>
Content-Type: application/json

{
    "type": "NEW_CHATBOT_MESSAGE",
    "new_chatbot_message": {
        "text": "hello world",
        "id": 123456,
        "conversation": { "id": "edbb9499-cccc-4d35-b21f-621fa95f2b3e", "type": "BOT" },
        "sender": { "type": "HUMAN" },
        "type": "TEXT",
        "sent_at": 1729429926140000
    }
}
```

### ۲.۴ قالب درخواست ارسال پیام

```http
POST https://open-api.divar.ir/v1/open-platform/chat/bot/conversations/{conversation_id}/messages
Content-Type: application/json
X-Api-Key: <کلید API>

{
  "type": "TEXT",
  "text_message": "سلام، این یک پیام آزمایشی است.",
  "buttons": { "rows": [ { "buttons": [ { "action": { "open_direct_link": "https://farshyar.ir" }, "caption": "ورود به سایت" } ] } ] }
}
```

### ۲.۵ پراکسی‌های خروجی دیوار (برای تنظیم فایروال سرور)

اگر سرور فایروال دارد، باید این آدرس‌ها را مجاز کند؛ درخواست‌های وب‌هوک از
این IPها می‌آیند:

```
78.111.6.41
78.111.6.42
78.111.6.43
31.214.250.128/27
```

---

## ۳. یک ابهام مستنداتی که باید عملاً تعیین شود

در تعریف رسمی OpenAPI کنار، برای مسیر ارسال پیام چت‌بات، `APIKey` و `OAuth`
در **یک** بلوک امنیتی آمده‌اند؛ یعنی از نظر تعریف، هر دو الزامی‌اند. اما:

- مستندات راهنمای کنار برای همین مسیر فقط `X-Api-Key` را نشان می‌دهد.
- نمونه‌های عمومی کارکردی نیز فقط `X-Api-Key` می‌فرستند.

**راهکار ما:** کلاینت طوری نوشته شده که اگر `FARSHYAR_ACCESS_TOKEN` تنظیم
شده باشد، هدر `Authorization: Bearer` را هم ارسال می‌کند؛ و ابزار
`tools/verify_kenar.py` هر دو مسیر را آزمایش می‌کند تا حالت فعال در حساب
کارفرما مشخص شود. بنابراین **هیچ‌کدام از دو حالت باعث توقف پروژه نمی‌شود.**

---

## ۴. رویهٔ اجرای فاز ۱ (گام‌به‌گام)

### گام ۱ — ساخت برنامه در پنل کنار

1. ورود به `https://divar.ir/kenar`
2. ساخت برنامه و انتخاب نامک (slug) — مثلاً `farshyar-bot`
3. ثبت مقادیر در فایل `.env`:
   - `FARSHYAR_APP_SLUG`
   - `FARSHYAR_API_KEY` (از بخش «کلیدهای API»)
   - `FARSHYAR_WEBHOOK_AUTH_KEY` (کلید شناسایی دلخواه خودمان)

### گام ۲ — دسترسی‌های کلید API

در پنل کنار، به کلید API این دسترسی داده شود:

- `CHAT_BOT_SEND_MESSAGE` — برای ارسال پاسخ

> برای دریافت پیام نیازی به دسترسی اضافه نیست؛ وب‌هوک بر اساس «آدرس ارسال
> رویدادها» کار می‌کند.

### گام ۳ — اجرای سرور و ثبت آدرس وب‌هوک

```bash
python run.py --host 0.0.0.0 --port 8080
```

اگر سرور دامنه و SSL ندارد، موقتاً با `ngrok` برای تست:

```bash
ngrok http 8080
```

در پنل کنار، «آدرس ارسال رویدادها» را روی این مقدار بگذارید:

```
https://<آدرس-شما>/webhook/kenar
```

(کلید شناسایی باید همان `FARSHYAR_WEBHOOK_AUTH_KEY` باشد.)

### گام ۴ — فعال‌کردن نقطهٔ تماس «شروع چت‌بات»

در پنل کنار → «نقاط تماس» → عمل `START_CHAT_BOT` را فعال کنید. با این کار
چت‌بات در آدرس زیر در دسترس قرار می‌گیرد:

```
https://divar.ir/chat/addon_<app_slug>
```

### گام ۵ — اجرای ابزار اثبات

```bash
# فقط بررسی پیکربندی و پاسخ سرورهای دیوار (بدون ارسال پیام)
python tools/verify_kenar.py

# ارسال یک پیام آزمایشی واقعی به یک مکالمه
python tools/verify_kenar.py --conversation-id <conversation_id> --send

# نمایش درخواست خامی که ارسال می‌شود (برای مستندسازی)
python tools/verify_kenar.py --conversation-id <id> --dry-run
```

### گام ۶ — اثبات دریافت پیام واقعی

```bash
# شبیه‌سازی رویداد واقعی روی سرور محلی
python tools/mock_event.py "قیمت فرش ۷۰۰ شانه چنده؟" --key <کلید شناسایی>
```

سپس یک پیام **واقعی** در چت‌بات دیوار بفرستید و در پنل مدیریت
(`http://<host>:8080/admin`) مشاهده کنید که مکالمه ثبت شده و پاسخ ارسال شده
است.

### گام ۷ — نتیجهٔ فاز ۱

| مورد بررسی | معیار قبولی |
|---|---|
| دریافت پیام واقعی از دیوار | رویداد در `/webhook/kenar` ثبت شود |
| ارسال پاسخ واقعی به مشتری | پاسخ در چت دیوار دیده شود |
| ثبت اطلاعات | مکالمه در پنل مدیریت و جدول `conversations` ثبت شود |
| پایداری | سرویس بدون خطا ۲۴ ساعت اجرا شود |

---

## ۵. آنچه در این مرحله تحویل داده شده است

- ✅ کلاینت کامل و رسمی کنار دیوار (`src/farshyar_bot/kenar.py`)
- ✅ سرور دریافت وب‌هوک با اعتبارسنجی کلید شناسایی
- ✅ ابزار اثبات اتصال (`tools/verify_kenar.py`)
- ✅ شبیه‌ساز رویداد دیوار (`tools/mock_event.py`)
- ✅ نمونهٔ اولیهٔ کامل ربات (پاسخ‌گویی قانون‌محور + منو + دکمه‌های تعاملی)
- ✅ پنل مدیریت برای مشاهدهٔ مکالمات و آزمودن پاسخ‌ها

## ۶. هزینه و زمان فاز ۱

- **زمان:** ۱ روز کاری (پس از دریافت کلید API و دسترسی‌ها از کارفرما)
- **پیش‌نیاز از سمت کارفرما:** دسترسی به پنل کنار و تأیید دسترسی
  `CHAT_BOT_SEND_MESSAGE` برای برنامه
