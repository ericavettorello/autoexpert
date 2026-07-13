-- Пользователь по умолчанию для создания дел (created_by: 1).
-- Запуск: docker compose exec -T db psql -U postgres -d autoexpert < scripts/seed_user.sql
-- После вставки обязательно установите пароль для входа (test_hash не подходит для логина):
--   docker compose exec api python scripts/set_admin_password.py admin@autoexpert.local ваш_пароль
INSERT INTO users (id, email, password_hash, role, created_at)
VALUES (1, 'admin@autoexpert.local', 'test_hash', 'admin', NOW())
ON CONFLICT (id) DO NOTHING;
