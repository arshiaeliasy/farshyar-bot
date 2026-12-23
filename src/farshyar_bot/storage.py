"""ذخیره‌سازی اطلاعات مشتریان و مکالمات در SQLite.

طبق نیازمندی‌های پروژه، این موارد ثبت می‌شوند:
• تعداد مشتریان و مکالمات
• نوع فرش موردعلاقهٔ مشتری و متراژ درخواستی
• تاریخ مکالمه
• متن پیام‌ها (برای پیگیری و جلوگیری از پردازش تکراری)
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Iterator

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    conversation_id   TEXT PRIMARY KEY,
    thread_key        TEXT,
    user_id           TEXT,
    post_token        TEXT,
    first_seen_at     TEXT NOT NULL,
    last_message_at   TEXT,
    message_count     INTEGER NOT NULL DEFAULT 0,
    reply_count       INTEGER NOT NULL DEFAULT 0,
    interested_product TEXT,
    interested_shane  INTEGER,
    interested_size_m INTEGER,
    handoff_requested INTEGER NOT NULL DEFAULT 0,
    meta              TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    conversation_id   TEXT PRIMARY KEY,
    awaiting          TEXT,
    last_product_id   TEXT,
    welcome_sent      INTEGER NOT NULL DEFAULT 0,
    seen_faqs         TEXT NOT NULL DEFAULT '[]',
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id      TEXT UNIQUE,
    conversation_id TEXT NOT NULL,
    direction       TEXT NOT NULL,
    sender_type     TEXT,
    sender_side     TEXT,
    msg_type        TEXT,
    text            TEXT,
    rule_id         TEXT,
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id);
CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at);

CREATE TABLE IF NOT EXISTS stats (
    key   TEXT PRIMARY KEY,
    value INTEGER NOT NULL DEFAULT 0
);
"""


def now_iso() -> str:
    return datetime.now(TEHRAN_TZ).replace(microsecond=0).isoformat()


def today_start_iso() -> str:
    midnight = datetime.now(TEHRAN_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.isoformat()


@dataclass
class Session:
    conversation_id: str
    awaiting: str | None = None
    last_product_id: str | None = None
    welcome_sent: bool = False
    seen_faqs: list[str] = field(default_factory=list)
    updated_at: str = ""

    def to_json(self) -> str:
        return json.dumps(
            {
                "conversation_id": self.conversation_id,
                "awaiting": self.awaiting,
                "last_product_id": self.last_product_id,
                "welcome_sent": self.welcome_sent,
                "seen_faqs": self.seen_faqs,
                "updated_at": self.updated_at,
            },
            ensure_ascii=False,
        )


class Storage:
    """لایهٔ دسترسی به داده‌ها (SQLite، سازگار با چندریسمانی)."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if self.db_path.parent and str(self.db_path.parent) not in ("", "."):
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    # ------------------------------------------------------------- plumbing
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def _cursor(self) -> Iterator[sqlite3.Cursor]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn.cursor()
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(SCHEMA)
            finally:
                conn.close()

    # ------------------------------------------------------------ counters
    def bump(self, key: str, amount: int = 1) -> None:
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO stats(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = value + excluded.value",
                (key, amount),
            )

    def counter(self, key: str) -> int:
        with self._cursor() as cur:
            cur.execute("SELECT value FROM stats WHERE key = ?", (key,))
            row = cur.fetchone()
            return int(row["value"]) if row else 0

    # --------------------------------------------------------------- dedup
    def already_processed(self, message_id: str) -> bool:
        if not message_id:
            return False
        with self._cursor() as cur:
            cur.execute("SELECT 1 FROM messages WHERE message_id = ? LIMIT 1", (message_id,))
            return cur.fetchone() is not None

    # ---------------------------------------------------------- sessions
    def get_session(self, conversation_id: str) -> Session:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM sessions WHERE conversation_id = ?", (conversation_id,))
            row = cur.fetchone()
        if not row:
            return Session(conversation_id=conversation_id)
        try:
            seen = json.loads(row["seen_faqs"] or "[]")
        except json.JSONDecodeError:
            seen = []
        return Session(
            conversation_id=row["conversation_id"],
            awaiting=row["awaiting"],
            last_product_id=row["last_product_id"],
            welcome_sent=bool(row["welcome_sent"]),
            seen_faqs=list(seen),
            updated_at=row["updated_at"] or "",
        )

    def save_session(self, session: Session) -> None:
        session.updated_at = now_iso()
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO sessions(conversation_id, awaiting, last_product_id, welcome_sent, seen_faqs, updated_at)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(conversation_id) DO UPDATE SET
                    awaiting = excluded.awaiting,
                    last_product_id = excluded.last_product_id,
                    welcome_sent = excluded.welcome_sent,
                    seen_faqs = excluded.seen_faqs,
                    updated_at = excluded.updated_at
                """,
                (
                    session.conversation_id,
                    session.awaiting,
                    session.last_product_id,
                    1 if session.welcome_sent else 0,
                    json.dumps(session.seen_faqs, ensure_ascii=False),
                    session.updated_at,
                ),
            )

    # ------------------------------------------------------ conversations
    def touch_conversation(
        self,
        conversation_id: str,
        *,
        thread_key: str | None = None,
        user_id: str | None = None,
        post_token: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> bool:
        """ثبت/به‌روزرسانی مکالمه. خروجی: True اگر مکالمه جدید باشد."""
        stamp = now_iso()
        with self._cursor() as cur:
            cur.execute("SELECT 1 FROM conversations WHERE conversation_id = ?", (conversation_id,))
            is_new = cur.fetchone() is None
            if is_new:
                cur.execute(
                    """
                    INSERT INTO conversations(
                        conversation_id, thread_key, user_id, post_token,
                        first_seen_at, last_message_at, message_count, meta
                    ) VALUES(?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        conversation_id,
                        thread_key,
                        user_id,
                        post_token,
                        stamp,
                        stamp,
                        json.dumps(meta or {}, ensure_ascii=False),
                    ),
                )
            else:
                cur.execute(
                    """
                    UPDATE conversations SET
                        last_message_at = ?,
                        user_id = COALESCE(?, user_id),
                        post_token = COALESCE(?, post_token),
                        thread_key = COALESCE(?, thread_key)
                    WHERE conversation_id = ?
                    """,
                    (stamp, user_id, post_token, thread_key, conversation_id),
                )
        if is_new:
            self.bump("customers")
        return is_new

    def increment_message_count(self, conversation_id: str, *, is_reply: bool) -> None:
        with self._cursor() as cur:
            if is_reply:
                cur.execute(
                    "UPDATE conversations SET reply_count = reply_count + 1 WHERE conversation_id = ?",
                    (conversation_id,),
                )
            else:
                cur.execute(
                    "UPDATE conversations SET message_count = message_count + 1 WHERE conversation_id = ?",
                    (conversation_id,),
                )

    def set_conversation_interest(
        self,
        conversation_id: str,
        *,
        product_id: str | None = None,
        product_title: str | None = None,
        shane: int | None = None,
        size_m: int | None = None,
        snapshot: bool = False,
    ) -> None:
        """ثبت نوع فرش موردعلاقه و متراژ درخواستی مشتری.

        اگر ``snapshot`` برابر True باشد (وقتی یک محصول مشخص تطبیق داده شده)،
        هر سه فیلد به‌صورت یک مجموعهٔ سازگار نوشته می‌شوند و مقدارهای قبلی پاک
        می‌شوند. بدون آن، اطلاعات محصولات مختلف در یک مکالمه با هم مخلوط
        می‌شد و گزارش «نوع فرش موردعلاقه» گمراه‌کننده بود.
        """
        fields: list[str] = []
        params: list[Any] = []
        if product_id or product_title:
            fields.append("interested_product = ?")
            params.append(product_title or product_id)
        if shane is not None or snapshot:
            fields.append("interested_shane = ?")
            params.append(shane)
        if size_m is not None or snapshot:
            fields.append("interested_size_m = ?")
            params.append(size_m)
        if not fields:
            return
        params.append(conversation_id)
        with self._cursor() as cur:
            cur.execute(
                f"UPDATE conversations SET {', '.join(fields)} WHERE conversation_id = ?",
                params,
            )

    def request_handoff(self, conversation_id: str) -> None:
        with self._cursor() as cur:
            cur.execute(
                "UPDATE conversations SET handoff_requested = 1 WHERE conversation_id = ?",
                (conversation_id,),
            )

    # ----------------------------------------------------------- messages
    def log_message(
        self,
        *,
        message_id: str | None,
        conversation_id: str,
        direction: str,
        sender_type: str | None = None,
        sender_side: str | None = None,
        msg_type: str | None = None,
        text: str | None = None,
        rule_id: str | None = None,
    ) -> bool:
        """ثبت پیام. خروجی: True اگر پیام جدید ثبت شد (تکراری نبود)."""
        with self._cursor() as cur:
            try:
                cur.execute(
                    """
                    INSERT INTO messages(
                        message_id, conversation_id, direction, sender_type,
                        sender_side, msg_type, text, rule_id, created_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        message_id,
                        conversation_id,
                        direction,
                        sender_type,
                        sender_side,
                        msg_type,
                        text,
                        rule_id,
                        now_iso(),
                    ),
                )
            except sqlite3.IntegrityError:
                return False
        self.bump("incoming_messages" if direction == "in" else "outgoing_messages")
        if direction == "out" and (msg_type or "").upper() == "ERROR":
            self.bump("send_errors")
        return True

    # --------------------------------------------------------- reporting
    def summary(self) -> dict[str, Any]:
        with self._cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM conversations")
            conversations = int(cur.fetchone()["c"])
            cur.execute(
                "SELECT COUNT(*) AS c FROM conversations WHERE first_seen_at >= ?",
                (today_start_iso(),),
            )
            today_conversations = int(cur.fetchone()["c"])
            cur.execute("SELECT COUNT(*) AS c FROM messages WHERE direction = 'in'")
            incoming = int(cur.fetchone()["c"])
            # تعداد پاسخ‌های ارسالی؛ فقط پیام‌های خروجی نوع TEXT (نه رکورد خطا)
            cur.execute("SELECT COUNT(*) AS c FROM messages WHERE direction = 'out' AND msg_type = 'TEXT'")
            outgoing = int(cur.fetchone()["c"])
            cur.execute("SELECT COUNT(*) AS c FROM conversations WHERE handoff_requested = 1")
            handoffs = int(cur.fetchone()["c"])
            cur.execute("SELECT COUNT(*) AS c FROM messages WHERE direction = 'out' AND msg_type = 'ERROR'")
            send_errors = int(cur.fetchone()["c"])
        return {
            "conversations": conversations,
            "today_conversations": today_conversations,
            "incoming_messages": incoming,
            "outgoing_messages": outgoing,
            "handoffs": handoffs,
            "send_errors": send_errors,
        }

    def conversation(self, conversation_id: str) -> dict[str, Any] | None:
        """دریافت مستقیم یک مکالمه (بدون اسکن فهرست)."""
        with self._cursor() as cur:
            cur.execute(
                """
                SELECT conversation_id, user_id, post_token, first_seen_at, last_message_at,
                       message_count, reply_count, interested_product, interested_shane,
                       interested_size_m, handoff_requested
                FROM conversations
                WHERE conversation_id = ?
                """,
                (conversation_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    def recent_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            cur.execute(
                """
                SELECT conversation_id, user_id, post_token, first_seen_at, last_message_at,
                       message_count, reply_count, interested_product, interested_shane,
                       interested_size_m, handoff_requested
                FROM conversations
                ORDER BY last_message_at DESC
                LIMIT ?
                """,
                (limit,),
            )
            return [dict(row) for row in cur.fetchall()]

    def conversation_messages(self, conversation_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            cur.execute(
                """
                SELECT direction, sender_type, msg_type, text, rule_id, created_at
                FROM messages
                WHERE conversation_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (conversation_id, limit),
            )
            return [dict(row) for row in reversed(cur.fetchall())]

    def product_interest_breakdown(self) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            cur.execute(
                """
                SELECT interested_product AS product, COUNT(*) AS c
                FROM conversations
                WHERE interested_product IS NOT NULL
                GROUP BY interested_product
                ORDER BY c DESC
                """
            )
            return [dict(row) for row in cur.fetchall()]

    def daily_counts(self, days: int = 14) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            cur.execute(
                """
                SELECT substr(first_seen_at, 1, 10) AS day, COUNT(*) AS c
                FROM conversations
                GROUP BY day
                ORDER BY day DESC
                LIMIT ?
                """,
                (days,),
            )
            return [dict(row) for row in reversed(cur.fetchall())]
