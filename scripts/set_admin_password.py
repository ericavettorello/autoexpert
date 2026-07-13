"""
Установка пароля пользователю по email (для входа в систему).

В БД должен храниться bcrypt-хеш пароля, а не произвольная строка.
Если пользователь был создан через seed_user.sql с password_hash='test_hash',
вход по паролю не сработает — нужно один раз установить настоящий пароль.

Локально (из корня проекта):
  python scripts/set_admin_password.py admin@autoexpert.local ваш_пароль

Через Docker (пароль в кавычках, чтобы не съедался спецсимволами):
  docker compose exec api python scripts/set_admin_password.py admin@autoexpert.local "ваш_пароль"
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.user import User


def main() -> None:
    if len(sys.argv) != 3:
        print("Использование: set_admin_password.py <email> <новый_пароль>")
        print("Всю команду вводите одной строкой, пароль в кавычках, например:")
        print('  docker compose exec api python scripts/set_admin_password.py admin@autoexpert.local "elena12"')
        sys.exit(1)
    email = sys.argv[1]
    password = sys.argv[2]
    db = SessionLocal()
    try:
        user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if not user:
            print(f"Пользователь с email {email!r} не найден.")
            sys.exit(1)
        user.password_hash = hash_password(password)
        db.commit()
        print(f"Пароль для {email} успешно обновлён. Можно входить с указанным паролем.")
    except Exception as e:
        db.rollback()
        print(f"Ошибка: {e}")
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    main()
