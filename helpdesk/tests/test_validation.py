"""Тесты ограничений полей и валидации на бэкенде."""

import sys
import unittest
from pathlib import Path

ROOT_DIR: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "backend"))
sys.path.insert(0, str(ROOT_DIR / "frontend"))

import services  # noqa: E402
import validation  # noqa: E402
from models import ValidationError  # noqa: E402
from security import is_valid_email, is_valid_password  # noqa: E402


class LimitsTests(unittest.TestCase):
    """Проверяет совпадение лимитов бэкенда и интерфейса."""

    def test_frontend_limits_match_backend(self) -> None:
        """Лимиты интерфейса не расходятся с сервисным слоем."""
        pairs = {
            "TITLE_MAX_LENGTH": services.TITLE_MAX_LENGTH,
            "DESCRIPTION_MAX_LENGTH": services.DESCRIPTION_MAX_LENGTH,
            "MESSAGE_MAX_LENGTH": services.MESSAGE_MAX_LENGTH,
            "LOCATION_MAX_LENGTH": services.LOCATION_MAX_LENGTH,
            "CATEGORY_MAX_LENGTH": services.CATEGORY_MAX_LENGTH,
            "FULL_NAME_MAX_LENGTH": services.FULL_NAME_MAX_LENGTH,
            "EMAIL_MAX_LENGTH": services.EMAIL_MAX_LENGTH,
            "PASSWORD_MIN_LENGTH": services.PASSWORD_MIN_LENGTH,
            "PASSWORD_MAX_LENGTH": services.PASSWORD_MAX_LENGTH,
        }
        for name, backend_value in pairs.items():
            with self.subTest(limit=name):
                self.assertEqual(getattr(validation, name), backend_value)


class BackendValidationTests(unittest.TestCase):
    """Проверяет границы валидаторов сервисного слоя."""

    def test_ticket_title_boundaries(self) -> None:
        """Тема из 200 символов допустима, 201 — нет."""
        services.validate_ticket("x" * services.TITLE_MAX_LENGTH)
        with self.assertRaises(ValidationError):
            services.validate_ticket("x" * (services.TITLE_MAX_LENGTH + 1))

    def test_ticket_description_boundaries(self) -> None:
        """Описание из 4000 символов допустимо, 4001 — нет."""
        services.validate_ticket("Тема", "x" * services.DESCRIPTION_MAX_LENGTH)
        with self.assertRaises(ValidationError):
            services.validate_ticket(
                "Тема", "x" * (services.DESCRIPTION_MAX_LENGTH + 1)
            )

    def test_message_boundaries(self) -> None:
        """Сообщение из 2000 символов допустимо, 2001 — нет."""
        services.validate_message("x" * services.MESSAGE_MAX_LENGTH)
        with self.assertRaises(ValidationError):
            services.validate_message("x" * (services.MESSAGE_MAX_LENGTH + 1))

    def test_empty_values_are_rejected(self) -> None:
        """Пустые обязательные значения отклоняются."""
        with self.assertRaises(ValidationError):
            services.validate_ticket("   ")
        with self.assertRaises(ValidationError):
            services.validate_message("   ")
        with self.assertRaises(ValidationError):
            services.validate_user("   ", "user@example.com", "123456")
        with self.assertRaises(ValidationError):
            services.validate_location("   ")
        with self.assertRaises(ValidationError):
            services.validate_category("   ")

    def test_password_boundaries(self) -> None:
        """Пароль из 6 символов допустим, из 5 и 129 — нет."""
        services.validate_password("x" * services.PASSWORD_MIN_LENGTH)
        services.validate_password("x" * services.PASSWORD_MAX_LENGTH)
        with self.assertRaises(ValidationError):
            services.validate_password("x" * (services.PASSWORD_MIN_LENGTH - 1))
        with self.assertRaises(ValidationError):
            services.validate_password("x" * (services.PASSWORD_MAX_LENGTH + 1))

    def test_user_and_location_boundaries(self) -> None:
        """ФИО, email и кабинет проверяются по своим лимитам."""
        services.validate_user(
            "x" * services.FULL_NAME_MAX_LENGTH,
            "user@example.com",
            "123456",
        )
        services.validate_location("x" * services.LOCATION_MAX_LENGTH)
        services.validate_category("x" * services.CATEGORY_MAX_LENGTH)
        with self.assertRaises(ValidationError):
            services.validate_user(
                "x" * (services.FULL_NAME_MAX_LENGTH + 1),
                "user@example.com",
                "123456",
            )
        with self.assertRaises(ValidationError):
            services.validate_user(
                "Имя",
                "x" * services.EMAIL_MAX_LENGTH + "@example.com",
                "123456",
            )


class FrontendValidationHelpersTests(unittest.TestCase):
    """Проверяет вспомогательные проверки интерфейса."""

    def test_email_structure(self) -> None:
        """Адрес должен содержать @ и доменную точку."""
        self.assertTrue(is_valid_email("user+tag@example.com"))
        self.assertFalse(is_valid_email("user.example.com"))
        self.assertFalse(is_valid_email("user@example"))

    def test_password_length(self) -> None:
        """Пароль проверяется по длине 6–128."""
        self.assertTrue(is_valid_password("123456"))
        self.assertTrue(is_valid_password("x" * 128))
        self.assertFalse(is_valid_password("12345"))
        self.assertFalse(is_valid_password("x" * 129))


if __name__ == "__main__":
    unittest.main()
