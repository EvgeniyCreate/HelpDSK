"""
Ограничения полей интерфейса.

Значения совпадают с ограничениями бэкенда (`backend/services.py`).
Синхронность проверяется тестом `tests/test_validation.py`.
"""

TITLE_MAX_LENGTH: int = 200
DESCRIPTION_MAX_LENGTH: int = 4000
MESSAGE_MAX_LENGTH: int = 2000
LOCATION_MAX_LENGTH: int = 200
CATEGORY_MAX_LENGTH: int = 100
FULL_NAME_MAX_LENGTH: int = 200
EMAIL_MAX_LENGTH: int = 150
PASSWORD_MIN_LENGTH: int = 6
PASSWORD_MAX_LENGTH: int = 128
