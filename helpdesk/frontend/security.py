"""Функции хеширования и проверки паролей для авторизации Helpdesk."""

import hashlib
import hmac
import secrets

from validation import EMAIL_MAX_LENGTH, PASSWORD_MAX_LENGTH, PASSWORD_MIN_LENGTH

_PBKDF2_ALGORITHM: str = "pbkdf2_sha256"
_PBKDF2_ITERATIONS: int = 260_000
_MAX_PBKDF2_ITERATIONS: int = 2_000_000
_SALT_BYTES: int = 16

EMAIL_FORMAT_ERROR: str = "Неверный формат электронной почты"
PASSWORD_FORMAT_ERROR: str = (
    f"Пароль должен быть от {PASSWORD_MIN_LENGTH} " f"до {PASSWORD_MAX_LENGTH} символов"
)


def hash_password(password: str) -> str:
    """Создаёт PBKDF2-хеш пароля с криптографически случайной солью."""
    salt: str = secrets.token_hex(_SALT_BYTES)
    digest: bytes = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("ascii"),
        _PBKDF2_ITERATIONS,
    )
    return f"{_PBKDF2_ALGORITHM}${_PBKDF2_ITERATIONS}${salt}${digest.hex()}"


def is_valid_email(email: str) -> bool:
    """Проверяет длину email и базовую структуру адреса."""
    value: str = email.strip()
    if not value or len(value) > EMAIL_MAX_LENGTH or value.count("@") != 1:
        return False
    local, domain = value.split("@")
    if not local or not domain or "." not in domain:
        return False
    return not any(character.isspace() for character in value)


def is_valid_password(password: str) -> bool:
    """Проверяет длину пароля: от 6 до 128 символов."""
    return PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH


def verify_password(password: str, password_hash: str) -> bool:
    """Сравнивает пароль с поддерживаемым PBKDF2-хешем без утечки по времени."""
    try:
        algorithm, iterations_text, salt, expected_digest = password_hash.split("$")
        iterations: int = int(iterations_text)
        if (
            algorithm != _PBKDF2_ALGORITHM
            or iterations < 1
            or iterations > _MAX_PBKDF2_ITERATIONS
        ):
            return False
        expected_bytes: bytes = bytes.fromhex(expected_digest)
        actual_digest: bytes = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("ascii"),
            iterations,
        )
    except (ValueError, TypeError, UnicodeEncodeError):
        return False

    return hmac.compare_digest(actual_digest, expected_bytes)
