"""نرمال‌سازی متن فارسی و استخراج موجودیت‌ها (شانه، متراژ، عدد).

هدف: مشتری ممکن است با اعداد فارسی، عربی، حروف عربی (ي/ك) یا فاصله‌گذاری
متفاوت بنویسد. پیش از هر تطبیق قانونی، متن را یکدست می‌کنیم.
"""

from __future__ import annotations

import re
import unicodedata

PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
ARABIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"

_DIGIT_MAP = {ord(ch): str(i) for i, ch in enumerate(PERSIAN_DIGITS)}
_DIGIT_MAP.update({ord(ch): str(i) for i, ch in enumerate(ARABIC_DIGITS)})

# نویسه‌های عربی -> فارسی
_CHAR_MAP = {
    "ي": "ی",
    "ى": "ی",
    "ك": "ک",
    "ﻻ": "لا",
    "ۀ": "ه",
    "ة": "ه",
    "ؤ": "و",
    "إ": "ا",
    "أ": "ا",
    "آ": "آ",
    "ـ": "",  # کشیده
    "\u200c": " ",  # نیم‌فاصله -> فاصله
    "\u200f": "",
    "\u200e": "",
    "\ufeff": "",
}

_DIACRITICS = re.compile(r"[\u064B-\u065F\u0670]")
_MULTISPACE = re.compile(r"\s+")

# واژه‌های عددی فارسی
WORD_NUMBERS: dict[str, int] = {
    "صفر": 0,
    "یک": 1,
    "دو": 2,
    "سه": 3,
    "چهار": 4,
    "پنج": 5,
    "شش": 6,
    "شیش": 6,
    "هفت": 7,
    "هشت": 8,
    "نه": 9,
    "ده": 10,
    "یازده": 11,
    "دوازده": 12,
    "سیزده": 13,
    "چهارده": 14,
    "پانزده": 15,
    "شانزده": 16,
    "هفده": 17,
    "هجده": 18,
    "نوزده": 19,
    "بیست": 20,
    "سی": 30,
    "چهل": 40,
    "پنجاه": 50,
    "شصد": 600,
    "ششصد": 600,
    "هفتصد": 700,
    "هشتصد": 800,
    "نهصد": 900,
    "هزار": 1000,
    "پانصد": 500,
    "پونصد": 500,
    "سیصد": 300,
    "دویست": 200,
    "چهارصد": 400,
}


def normalize(text: str) -> str:
    """متن فارسی را برای تطبیق قانونی یکدست می‌کند."""
    if not text:
        return ""
    # حذف نیم‌فاصله و اعراب و یکدست‌سازی نویسه‌ها
    out = unicodedata.normalize("NFKC", str(text))
    out = "".join(_CHAR_MAP.get(ch, ch) for ch in out)
    out = _DIACRITICS.sub("", out)
    out = out.translate(_DIGIT_MAP)
    out = out.replace("‌", " ")
    out = _MULTISPACE.sub(" ", out)
    return out.strip().lower()


def normalize_keyword(text: str) -> str:
    """نرمال‌سازی مخصوص کلیدواژه‌ها (بدون نیم‌فاصله و با فاصله یکسان)."""
    return normalize(text)


def to_ascii_digits(text: str) -> str:
    return normalize(text)


def format_toman(value: int) -> str:
    """قالب‌بندی عدد با جداکننده هزارگان فارسی."""
    return f"{int(value):,}".replace(",", "٬")


def to_persian_digits(text: str) -> str:
    """تبدیل رقم‌های لاتین به رقم‌های فارسی."""
    out = []
    for ch in str(text):
        if "0" <= ch <= "9":
            out.append(PERSIAN_DIGITS[ord(ch) - ord("0")])
        else:
            out.append(ch)
    return "".join(out)


def format_toman_fa(value: int) -> str:
    """قالب‌بندی قیمت با جداکننده هزارگان و رقم‌های فارسی (برای نمایش به مشتری)."""
    return to_persian_digits(format_toman(value))


def _digits_only(value: str) -> str:
    return re.sub(r"[^0-9]", "", value)


_NUMBER_RE = re.compile(r"(\d+)")


def extract_numbers(text: str) -> list[int]:
    norm = normalize(text)
    return [int(m) for m in _NUMBER_RE.findall(norm)]


def word_in(text: str, word: str) -> bool:
    """بررسی وجود یک واژهٔ فارسی به‌صورت مستقل (نه به‌عنوان بخشی از واژهٔ دیگر).

    متن باید از قبل با ``normalize`` یکدست شده باشد.
    """
    if not word:
        return False
    pattern = r"(?<![^\s])" + re.escape(word) + r"(?![^\s])"
    return re.search(pattern, text) is not None


def _numeric_keyword_in(text: str, key: str) -> bool:
    """تطبیق کلیدواژه‌ای که شامل عدد است، با مرز دقیق عدد.

    اگر کلیدواژه با رقم شروع شود، بلافاصله قبل از آن نباید رقمی باشد؛ اگر با
    رقم تمام شود، بلافاصله بعد از آن نباید رقمی باشد.

    بدون این بررسی، «۷۰۰» داخل «۱۷۰۰» و «۵۰۰ شانه» داخل «۱۵۰۰ شانه» پیدا
    می‌شد و ربات قیمت اشتباه اعلام می‌کرد — خطرناک‌ترین خطا در یک ربات فروش.
    """
    pattern = re.escape(key)
    if key[0].isdigit():
        pattern = r"(?<!\d)" + pattern
    if key[-1].isdigit():
        pattern = pattern + r"(?!\d)"
    return re.search(pattern, text) is not None


def _word_numbers_in(text: str) -> list[int]:
    norm = normalize(text)
    found: list[int] = []
    for word, value in sorted(WORD_NUMBERS.items(), key=lambda kv: -len(kv[0])):
        if word_in(norm, word):
            found.append(value)
    return found


# --------------------------------------------------------------------- شانه
# مشتری ممکن است بنویسد «۷۰۰ شانه»، «شانه ۷۰۰»، «شانه‌ای ۸۰۰» یا «۱۲۰۰شانه».
_SHANE_RE = re.compile(r"(\d{3,4})\s*(?:شانه|شان)")


def extract_shane(text: str) -> int | None:
    """استخراج تراکم (شانه) از متن، در هر دو ترتیب عدد و واژه."""
    norm = normalize(text)
    if "شان" in norm:
        match = _SHANE_RE.search(norm)
        if match:
            return int(match.group(1))
        # حالت «شانه ۷۰۰» یا «شانه‌ای ۸۰۰» (عدد بعد از واژه)
        for number in extract_numbers(norm):
            if 200 <= number <= 2000:
                return number
        # حالت «هفتصد شانه»
        for word in _word_numbers_in(norm):
            if 200 <= word <= 2000:
                return word
    return None


# -------------------------------------------------------------------- متراژ
_SIZE_WORDS = {
    "شش": 6,
    "شیش": 6,
    "نه": 9,
    "دوازده": 12,
    "هشت": 8,
    "ده": 10,
}
_SIZE_RE = re.compile(r"(\d{1,2})\s*(?:متری|متره|متر)")
# واژه‌هایی که اگر عددی کنارشان بیاید، آن عدد متراژ است: «متراژ ۶»، «ابعاد ۹»
_SIZE_LABEL_WORDS = ("متراژ", "ابعاد", "سایز")
_SIZE_AFTER_LABEL_RE = re.compile(r"(?:متراژ|ابعاد|سایز)\s*(\d{1,2})")


def extract_size_m(text: str) -> int | None:
    """استخراج متراژ فرش (۶، ۹، ۱۲ متری) در نگارش‌های مختلف."""
    norm = normalize(text)

    match = _SIZE_RE.search(norm)
    if match:
        value = int(match.group(1))
        if 1 <= value <= 40:
            return value

    match = _SIZE_AFTER_LABEL_RE.search(norm)
    if match:
        value = int(match.group(1))
        if 1 <= value <= 40:
            return value

    if any(word_in(norm, label) for label in _SIZE_LABEL_WORDS):
        for number in extract_numbers(norm):
            if 1 <= number <= 40:
                return number

    if "متری" in norm:
        for word, value in _SIZE_WORDS.items():
            if word_in(norm, word):
                return value
    return None


# --------------------------------------------------------------- قصد کاربر
_PRICE_WORDS = ("قیمت", "قیمتت", "چند", "چنده", "چقدر", "هزینه", "نرخ", "بهاء", "بها", "تومان", "میلیون", "گرون", "ارزون")
_GREETING_WORDS = ("سلام", "درود", "صبح بخیر", "ظهر بخیر", "شب بخیر", "وقت بخیر", "خسته نباشید")
_AVAILABILITY_WORDS = ("موجود", "هست", "دارید", "دارین", "موجودی")


def is_price_question(text: str) -> bool:
    norm = normalize(text)
    return any(word in norm for word in _PRICE_WORDS)


def is_greeting(text: str) -> bool:
    norm = normalize(text)
    if not norm:
        return False
    stripped = norm
    for word in _GREETING_WORDS:
        stripped = stripped.replace(word, " ")
    stripped = _MULTISPACE.sub(" ", stripped).strip(" ؟?!.،")
    return len(stripped) <= 3


def is_availability_question(text: str) -> bool:
    norm = normalize(text)
    return any(word in norm for word in _AVAILABILITY_WORDS)


def keyword_hits(text: str, keywords: list[str]) -> int:
    """تعداد کلیدواژه‌هایی که در متن پیدا می‌شوند.

    کلیدواژه‌هایی که شامل رقم هستند با مرز دقیق عدد بررسی می‌شوند تا «۷۰۰» با
    «۱۷۰۰» یا «۵۰۰ شانه» با «۱۵۰۰ شانه» تطبیق داده نشود؛ بقیه به‌صورت
    زیررشته (چون فارسی فاصله‌گذاری آزاد دارد).
    """
    norm = normalize(text)
    hits = 0
    for keyword in keywords:
        key = normalize_keyword(keyword)
        if not key:
            continue
        if key[0].isdigit() or key[-1].isdigit():
            # متن نرمال‌شده رقم‌های فارسی را به لاتین تبدیل می‌کند
            if _numeric_keyword_in(norm, key):
                hits += 1
        elif key in norm:
            hits += 1
    return hits
