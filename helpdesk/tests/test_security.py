"""Проверки безопасного хранения и проверки паролей Helpdesk."""

import sys
import unittest
from pathlib import Path

ROOT_DIR: Path = Path(__file__).resolve().parents[1]
FRONTEND_DIR: Path = ROOT_DIR / "frontend"
sys.path.insert(0, str(FRONTEND_DIR))
sys.path.insert(0, str(ROOT_DIR))

from frontend.security import (  # noqa: E402
    hash_password,
    is_valid_email,
    is_valid_password,
    verify_password,
)


class InputValidationTests(unittest.TestCase):
    """Проверяет допустимые форматы email и паролей."""

    def test_email_requires_basic_structure(self) -> None:
        valid_emails = (
            "user.name1@example.com",
            "A1@helpdesk.local",
            "user+tag@example.com",
        )
        invalid_emails = (
            "userexample.com",
            "user@example",
            "user@@example.com",
            "user@",
            "@example.com",
            "user @example.com",
        )

        for email in valid_emails:
            with self.subTest(email=email):
                self.assertTrue(is_valid_email(email))
        for email in invalid_emails:
            with self.subTest(email=email):
                self.assertFalse(is_valid_email(email))

    def test_password_length_is_six_to_one_hundred_twenty_eight(
        self,
    ) -> None:
        valid_passwords = ("123456", "Abcd123!", "x" * 128, "пароль123!")
        invalid_passwords = ("12345", "x" * 129, "")

        for password in valid_passwords:
            with self.subTest(password=password):
                self.assertTrue(is_valid_password(password))
        for password in invalid_passwords:
            with self.subTest(password=password):
                self.assertFalse(is_valid_password(password))


class PasswordHashingTests(unittest.TestCase):
    """Проверяет кодирование паролей без обращения к базе данных."""

    def test_hash_can_be_verified_with_original_password(self) -> None:
        """Хеш подтверждает исходный пароль."""
        password_hash = hash_password("correct horse battery staple")

        self.assertTrue(verify_password("correct horse battery staple", password_hash))

    def test_same_password_gets_a_different_salted_hash(self) -> None:
        """Соль делает хеши одинаковых паролей различными."""
        first_hash = hash_password("same password")
        second_hash = hash_password("same password")

        self.assertNotEqual(first_hash, second_hash)
        self.assertTrue(verify_password("same password", first_hash))
        self.assertTrue(verify_password("same password", second_hash))

    def test_wrong_password_is_rejected(self) -> None:
        """Неверный пароль не проходит проверку."""
        password_hash = hash_password("correct password")

        self.assertFalse(verify_password("wrong password", password_hash))

    def test_tampered_hash_is_rejected(self) -> None:
        """Изменённый дайджест не принимается."""
        password_hash = hash_password("correct password")
        algorithm, iterations, salt, _digest = password_hash.split("$")
        tampered_hash = f"{algorithm}${iterations}${salt}${'0' * 64}"

        self.assertFalse(verify_password("correct password", tampered_hash))

    def test_malformed_hash_is_rejected(self) -> None:
        """Повреждённый формат и чрезмерное число итераций отклоняются."""
        malformed_hashes = (
            "",
            "not-a-hash",
            "pbkdf2_sha256$invalid$salt$digest",
            "pbkdf2_sha256$999999999999999999999999$salt$" + "0" * 64,
        )
        for password_hash in malformed_hashes:
            with self.subTest(password_hash=password_hash):
                self.assertFalse(verify_password("password", password_hash))


if __name__ == "__main__":
    unittest.main()
