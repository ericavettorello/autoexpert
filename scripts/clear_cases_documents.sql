-- Очистка таблиц cases и documents (порядок из-за FK: сначала documents)
DELETE FROM documents;
DELETE FROM cases;
