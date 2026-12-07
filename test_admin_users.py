"""Тесты управления пользователями и защиты администратора (AD-*, RS-02)."""

import sys
import unittest
from dataclasses import fields
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import DEFAULT_ADMIN_EMAIL, SqliteTestCase, data  # noqa: E402
from models import User, UserRole, ValidationError  # noqa: E402


class AdminUsersTests(SqliteTestCase):
    """Проверяет администратора по умолчанию, роли, пароли и удаление."""

    def default_admin(self) -> User:
        """Создаёт администратора по умолчанию так же, как при запуске."""
        data.ensure_admin()
        with self.session_factory() as db:
            user = db.query(User).filter(User.email == DEFAULT_ADMIN_EMAIL).one()
            db.expunge(user)
            return user

    def role_in_db(self, email: str) -> UserRole:
        """Читает роль пользователя из БД."""
        with self.session_factory() as db:
            return db.query(User).filter(User.email == email).one().role

    def test_default_admin_is_hidden_from_user_list(self) -> None:
        """AD-01. Администратора по умолчанию нет в списке пользователей."""
        self.default_admin()

        emails = [row.email for row in data.get_all_users()]

        self.assertNotIn(DEFAULT_ADMIN_EMAIL, emails)
        self.assertIn(self.admin.email, emails)
        self.assertEqual(data.get_all_users(DEFAULT_ADMIN_EMAIL), [])

    def test_default_admin_role_is_restored_on_startup(self) -> None:
        """AD-02. Роль, изменённая в БД, после запуска снова ADMIN; в списке его нет."""
        self.default_admin()
        with self.session_factory() as db:
            db.query(User).filter(
                User.email == DEFAULT_ADMIN_EMAIL
            ).one().role = UserRole.AGENT
            db.commit()
        self.assertEqual(self.role_in_db(DEFAULT_ADMIN_EMAIL), UserRole.AGENT)

        data.ensure_admin()

        self.assertEqual(self.role_in_db(DEFAULT_ADMIN_EMAIL), UserRole.ADMIN)
        self.assertNotIn(DEFAULT_ADMIN_EMAIL, [r.email for r in data.get_all_users()])

    def test_role_change_is_saved_and_searchable_by_role_name(self) -> None:
        """AD-03. Роль сохраняется; поиск по названию роли фильтрует список."""
        self.assertTrue(data.update_user_role(self.requester.id, "AGENT"))

        self.assertEqual(self.role_in_db(self.requester.email), UserRole.AGENT)
        row = next(r for r in data.get_all_users() if r.user_id == self.requester.id)
        self.assertEqual((row.role, row.role_key), ("Исполнитель", "AGENT"))
        found = {r.email for r in data.get_all_users("исполн")}
        self.assertIn(self.requester.email, found)
        self.assertNotIn(self.other_requester.email, found)

    def test_role_change_rejects_unknown_role_and_user(self) -> None:
        """AD-03. Неизвестная роль и несуществующий пользователь отклоняются."""
        self.assertFalse(data.update_user_role(self.requester.id, "SUPERUSER"))
        self.assertFalse(data.update_user_role(999_999, "AGENT"))
        self.assertEqual(self.role_in_db(self.requester.email), UserRole.REQUESTER)

    def test_default_admin_is_protected_from_changes(self) -> None:
        """AD-04. Роль, пароль и удаление администратора по умолчанию отклоняются."""
        admin = self.default_admin()
        old_hash = admin.password_hash

        self.assertFalse(data.update_user_role(admin.id, "AGENT"))
        self.assertFalse(data.update_user_password(admin.id, "NewPass123!"))
        self.assertFalse(data.delete_user(admin.id))

        self.assertEqual(self.role_in_db(DEFAULT_ADMIN_EMAIL), UserRole.ADMIN)
        with self.session_factory() as db:
            stored = db.query(User).filter(User.email == DEFAULT_ADMIN_EMAIL).one()
            self.assertEqual(stored.password_hash, old_hash)

    def test_delete_user_removes_only_that_user(self) -> None:
        """AD-05. После подтверждённого удаления пользователь исчезает из списка."""
        victim = data.create_user(
            "Тестовый Удаляемый", "victim@example.com", "AGENT", "Pass123!"
        )

        self.assertTrue(data.delete_user(victim.user_id))

        emails = [row.email for row in data.get_all_users()]
        self.assertNotIn("victim@example.com", emails)
        self.assertIn(self.agent.email, emails)

    def test_delete_user_unknown_id_returns_false(self) -> None:
        """AD-05. Удаление несуществующего пользователя ничего не ломает."""
        self.assertFalse(data.delete_user(999_999))

    def test_password_change_validates_length_and_allows_new_login(self) -> None:
        """AD-07. Короткий пароль отклоняется; с новым паролем вход работает."""
        user = data.create_user(
            "Смена Пароля", "pw@example.com", "REQUESTER", "OldPass1!"
        )

        with self.assertRaises(ValidationError):
            data.update_user_password(user.user_id, "123")
        self.assertIsNotNone(data.authenticate_user("pw@example.com", "OldPass1!"))

        self.assertTrue(data.update_user_password(user.user_id, "NewPass2!"))

        self.assertIsNotNone(data.authenticate_user("pw@example.com", "NewPass2!"))
        self.assertIsNone(data.authenticate_user("pw@example.com", "OldPass1!"))

    def test_password_is_never_exposed_in_user_rows(self) -> None:
        """AD-08. В данных админки нет пароля, в БД хранится только хеш."""
        user = data.create_user(
            "Скрытый Пароль", "hidden@example.com", "REQUESTER", "Secret123!"
        )

        rows = data.get_all_users()
        field_names = {field.name for field in fields(rows[0])}

        self.assertFalse({"password", "password_hash"} & field_names)
        for row in rows + [user]:
            self.assertNotIn("Secret123!", repr(row))
        with self.session_factory() as db:
            stored = db.query(User).filter(User.email == "hidden@example.com").one()
            self.assertNotEqual(stored.password_hash, "Secret123!")
            self.assertTrue(stored.password_hash.startswith("pbkdf2_sha256$"))

    def test_create_user_rejects_duplicate_email_case_insensitive(self) -> None:
        """AD-03. Пользователь с тем же email (в другом регистре) не создаётся."""
        data.create_user("Первый", "dup@example.com", "REQUESTER", "Pass123!")

        with self.assertRaises(ValidationError):
            data.create_user("Второй", "DUP@example.com", "REQUESTER", "Pass123!")

    def test_repeated_startup_does_not_duplicate_admin(self) -> None:
        """RS-02. Повторный запуск: администратор не дублируется, данные те же."""
        first = self.default_admin()
        users_before = len(data.get_all_users())

        data.ensure_admin()
        data.ensure_admin()

        with self.session_factory() as db:
            admins = db.query(User).filter(User.email == DEFAULT_ADMIN_EMAIL).all()
            self.assertEqual(len(admins), 1)
            self.assertEqual(admins[0].id, first.id)
            self.assertEqual(admins[0].password_hash, first.password_hash)
            self.assertEqual(admins[0].role, UserRole.ADMIN)
        self.assertEqual(len(data.get_all_users()), users_before)


if __name__ == "__main__":
    unittest.main()
