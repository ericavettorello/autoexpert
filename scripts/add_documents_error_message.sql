-- Добавить в таблицу documents колонку error_message (аналог миграции 004_doc_error).
-- Выполнить в pgAdmin в базе autoexpert: Query Tool → вставить и выполнить (F5).

ALTER TABLE public.documents
ADD COLUMN IF NOT EXISTS error_message TEXT;

-- Пометить миграцию как применённую, чтобы alembic upgrade head не пытался применить 004 повторно.
UPDATE alembic_version
SET version_num = '004_doc_error'
WHERE version_num = '003_case_result';
