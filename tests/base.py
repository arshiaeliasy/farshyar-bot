"""راه‌اندازی مشترک تست‌ها."""

from __future__ import annotations

import gc
import os
import shutil
import stat
import sys
import unittest
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC = PROJECT_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from farshyar_bot.config import BotConfig, Secrets  # noqa: E402

# پوشهٔ کار موقت تست‌ها داخل خود پروژه ساخته می‌شود تا به مسیرهای سیستمی
# (که ممکن است محدود باشند) وابسته نباشیم.
TMP_ROOT = PROJECT_ROOT / ".test-tmp"


def _on_rm_error(func, path, exc_info):  # pragma: no cover - فقط در ویندوز
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except Exception:
        pass


class TempConfigMixin(unittest.TestCase):
    """یک پوشهٔ config موقت برای هر تست می‌سازد تا فایل‌های واقعی دست‌نخورده بمانند."""

    def setUp(self) -> None:  # noqa: D102
        super().setUp()
        self._tmp_path = TMP_ROOT / f"{self.__class__.__name__}-{uuid.uuid4().hex[:10]}"
        self._tmp_path.mkdir(parents=True, exist_ok=True)
        self.config_dir = self._tmp_path / "config"
        shutil.copytree(PROJECT_ROOT / "config", self.config_dir)
        self.secrets = Secrets(
            api_key="test-api-key",
            webhook_auth_key="test-ident-key",
            app_slug="farshyar-test",
            admin_user="admin",
            admin_password="secret",
        )
        self.config = BotConfig(secrets=self.secrets, config_dir=self.config_dir)

    def tearDown(self) -> None:  # noqa: D102
        # اتصال‌های SQLite ابتدا آزاد می‌شوند تا حذف فایل روی ویندوز ممکن باشد.
        gc.collect()
        if self._tmp_path.exists():
            shutil.rmtree(self._tmp_path, onexc=_on_rm_error)
        super().tearDown()

    def temp_path(self, name: str) -> Path:
        return self._tmp_path / name

