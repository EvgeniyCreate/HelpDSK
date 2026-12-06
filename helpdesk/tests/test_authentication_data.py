"""Интеграционные тесты проверки учётных данных на SQLite в памяти."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT_DIR: Path = Path(__file__).resolve().parents[1]
FRONTEND_DIR: Path = ROOT_DIR / "frontend"
BACKEND_DIR: Path = ROOT_DIR / "backend"
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(FRONTEND_DIR))
sys.path.insert(0, str(ROOT_DIR))

from frontend import data  # noqa: E402
from frontend.security import hash_password  # noqa: E402
from database import Base  # noqa: E402
from models import User, UserRole, ValidationError  # noqa: E402


class AuthenticateUserTests(unittest.TestCase):
    """Проверяет поиск пользователя и сопоставление пароля через слой данных."""

    def setUp(self) -> None:
        """Создаёт изолированную БД и пользователя для каждого теста."""
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)
        self.session_patch = patch.object(data, "SessionLocal", self.session_factory)
        self.session_patch.start()

        with self.session_factory() as db:
            db.add(
                User(
                    full_name="Тестовый пользователь",
                    email="test@example.com",
                    password_hash=hash_password("correct password"),
                    role=UserRole.REQUESTER,
                )
            )
            db.commit()

    def tearDown(self) -> None:
        """Освобождает соединение и возвращает фабрику сессий приложения."""
        self.session_patch.stop()
        self.engine.dispose()

    def test_authentication_accepts_email_case_insensitively(self) -> None:
        """Вход принимает email без учёта регистра и возвращает запись пользователя."""
        user = data.authenticate_user("TEST@EXAMPLE.COM", "correct password")

        if user is None:
            self.fail("Корректный пароль и email должны пройти проверку")
        self.assertEqual(user.email, "test@example.com")

    def test_authentication_rejects_wrong_password(self) -> None:
        """Неверный пароль не аутентифицирует существующего пользователя."""
        self.assertIsNone(data.authenticate_user("test@example.com", "wrong password"))

    def test_authentication_rejects_unknown_email(self) -> None:
        """Неизвестный email не аутентифицируется."""
        self.assertIsNone(data.authenticate_user("missing@example.com", "any password"))

    def test_authentication_rejects_invalid_email_format(self) -> None:
        """Некорректный email не проходит проверку входа."""
        self.assertIsNone(data.authenticate_user("invalid-email", "any password"))

    def test_create_user_rejects_invalid_email_or_password(self) -> None:
        """Создание пользователя отклоняет email и пароль вне заданного формата."""
        with self.assertRaises(ValidationError):
            data.create_user(
                "Новый пользователь",
                "invalid-email",
                "REQUESTER",
                "ValidPass123!",
            )
        with self.assertRaises(ValidationError):
            data.create_user(
                "Новый пользователь",
                "new@example.com",
                "REQUESTER",
                "short",
            )

    def test_update_password_rejects_invalid_format(self) -> None:
        """Пароль вне заданного формата не сохраняется."""
        with self.assertRaises(ValidationError):
            data.update_user_password(1, "short")

    def test_change_own_password_updates_only_after_current_password_check(
        self,
    ) -> None:
        """Смена своего пароля требует старый пароль и сохраняет новый хеш."""
        self.assertTrue(
            data.change_own_password(
                1,
                "correct password",
                "new correct password",
            )
        )
        self.assertIsNone(
            data.authenticate_user("test@example.com", "correct password")
        )
        self.assertIsNotNone(
            data.authenticate_user("test@example.com", "new correct password")
        )

    def test_change_own_password_rejects_wrong_current_password(self) -> None:
        """Неверный старый пароль не изменяет учётные данные."""
        with self.assertRaises(ValueError):
            data.change_own_password(1, "wrong password", "new correct password")

        self.assertIsNotNone(
            data.authenticate_user("test@example.com", "correct password")
        )

    def test_change_own_password_rejects_invalid_or_reused_password(self) -> None:
        """Новый пароль должен соответствовать длине и отличаться от старого."""
        with self.assertRaises(ValidationError):
            data.change_own_password(1, "correct password", "short")
        with self.assertRaises(ValidationError):
            data.change_own_password(1, "correct password", "correct password")

    def test_create_user_rejects_duplicate_email(self) -> None:
        """Повторный email отклоняется с понятной ошибкой."""
        with self.assertRaises(ValidationError) as context:
            data.create_user(
                "Другой пользователь",
                "test@example.com",
                "REQUESTER",
                "ValidPass123!",
            )
        self.assertEqual(context.exception.field, "email")


if __name__ == "__main__":
    unittest.main()
