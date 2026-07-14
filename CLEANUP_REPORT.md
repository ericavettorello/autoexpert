# CLEANUP_REPORT — AUTOEXPERT

**Дата:** 2026-07-13  
**Ветка:** `cleanup/project-files`  
**Исполнитель:** автоматическая инвентаризация и очистка (без изменения бизнес-логики)

---

## 1. Git

| Шаг | Статус |
|-----|--------|
| Репозиторий под Git | ✅ `git init` выполнен (до очистки проект не был под Git) |
| Ветка `cleanup/project-files` | ✅ создана, root-commit `209e3cc` |
| Коммит | ✅ `chore: project file cleanup and initial repository snapshot` (155 файлов) |

**Примечание:** отдельный pre-cleanup коммит на `master` не создан — репозиторий инициализировался уже после удаления кэша и временных файлов. Удалённые артефакты (`__pycache__`, `_tmp_*.docx`, дубль логов) никогда не попадали в историю Git. Для коммитов использована локальная идентичность `-c user.name/email` (глобальный `git config` не менялся).

---

## 2. Размер проекта

| Метрика | Значение |
|---------|----------|
| Полный размер на диске (с `storage/`, `.venv/`, `node_modules/`) | ~3.41 GB |
| Код и конфигурация (без `storage/`, `.venv/`, `node_modules/`) до очистки | ~1.44 MB (оценка после удаления кэша; до очистки кэш добавлял ~50–200 KB) |
| Код и конфигурация после очистки | ~1.44 MB |
| `storage/` (пользовательские данные) | ~3.4 GB — **не тронуто** |

Основной объём проекта — пользовательский `storage/`, не затронутый очисткой.

---

## 3. Удалённые файлы и папки

### 3.1. Кэш и временные артефакты (автоматически)

| Объект | Причина удаления | Проверка |
|--------|------------------|----------|
| `app/**/__pycache__/` (9 каталогов) | Python bytecode cache, пересоздаётся при запуске | Нет импортов/ссылок; исключено в `.gitignore` |
| `tests/**/__pycache__/` | То же | 108 тестов OK после удаления |
| `_tmp_damage_test.docx` (корень) | Временный DOCX теста | Grep: нет ссылок в коде; шаблоном не является |
| `autoexpert-frontend/tsconfig.tsbuildinfo` | Кэш TypeScript (`tsc -b`) | Пересоздаётся сборкой; добавлено в `.gitignore` |
| `autoexpert-frontend/dist/` | Production-сборка Vite | Пересоздаётся `npm run build`; в `.gitignore` |

### 3.2. Дублирующие / ошибочные логи

| Объект | Причина | Актуальный аналог |
|--------|---------|-------------------|
| `autoexpert-frontend/logs/autoexpert.log` | Frontend не пишет файловые логи; backend использует `app/core/logger.py` → `logs/autoexpert.log` | `logs/autoexpert.log` |
| `autoexpert-frontend/logs/` (каталог) | Случайно созданный дубль | `logs/` в корне проекта |

Проверка после очистки: запись `app.cleanup_test | cleanup log smoke` появилась только в `logs/autoexpert.log`.

### 3.3. Пустые placeholder-каталоги (без использования в коде)

| Каталог | Содержимое до удаления | Проверка |
|---------|------------------------|----------|
| `uploads/` | только `.gitkeep` | Grep/Docker/nginx: нет ссылок |
| `worker/` | только `.gitkeep` | Celery worker в `docker-compose.yml` — сервис, не эта папка |
| `generated_docs/` | только `.gitkeep` | DOCX генерируется в `storage/` через `generate_expert_docx.py` |

### 3.4. Не удалялось намеренно

| Объект | Причина сохранения |
|--------|-------------------|
| `storage/` (~3.4 GB) | Пользовательские материалы |
| `.env` | Локальная конфигурация (в `.gitignore`) |
| `logs/autoexpert.log` | Рабочий лог (содержимое сохранено) |
| `logs/.gitkeep` | Удерживает каталог в репозитории |
| `templates/.gitkeep` | Зарезервировано под шаблоны отчётов |
| `node_modules/` | Пересоздаваемые зависимости; не удалялись |
| `.venv/` | Локальное окружение Python |

---

## 4. Дубликаты по содержимому (хеш)

Сканирование `app/`, `tests/`, `autoexpert-frontend/src/`:

- **Полных дубликатов по SHA-256:** 0 групп
- Файлы с похожими именами (`finalize_*`, `*_final_*`) — **разное назначение**, не дубли

---

## 5. Обновлённые конфигурации (не удаления)

| Файл | Изменение |
|------|-----------|
| `.gitignore` (корень) | Исключены кэш, `storage/`, `.env`, `*.log`, `autoexpert-frontend/dist`, `node_modules`, `_tmp_*` |
| `autoexpert-frontend/.gitignore` | Добавлены `logs/`, `tsconfig.tsbuildinfo` |
| `logs/.gitkeep` | Создан для фиксации каталога логов |

**Импорты и ссылки в коде не менялись** — удалялись только неиспользуемые артефакты.

---

## 6. Мёртвый код — требует ручного решения

| Файл | Статус | Рекомендация |
|------|--------|--------------|
| `app/services/reporting/docx_export.py` | Заглушка `build_case_docx()`; **нет импортов** | Актуальная генерация — `generate_expert_docx.py`. Можно удалить после подтверждения, что stub не нужен для roadmap |
| `app/services/parsing/relatedness.py` | Заглушка `compute_relatedness()`; **нет импортов** | Планируемый модуль; удалить или реализовать |
| `templates/` | Только `.gitkeep`; шаблоны DOCX создаются программно в `generate_expert_docx.py` | Оставить каталог или удалить `.gitkeep`, если шаблоны не планируются |

---

## 7. Зависимости

**Python (`requirements.txt`)** и **npm (`package.json`)** — зависимости **не удалялись**.  
Причина: возможны динамические импорты, OCR, DOCX, Celery, Docker production.

Локальный `.venv` был неполным; для проверки FastAPI выполнен `pip install -r requirements.txt` (не коммитится).

---

## 8. Инвентаризация по категориям

| Категория | Результат |
|-----------|-----------|
| Файлы `old/backup/copy/temp/tmp/final/new/test2` | Не найдены (кроме легитимных имён вроде `finalize_*`) |
| `.pytest_cache`, `.mypy_cache`, `.ruff_cache` | Не обнаружены |
| Пустые случайные папки во frontend/backend | Удалены placeholder-каталоги (см. §3.3) |
| Устаревшие Docker-файлы | `Dockerfile`, `docker-compose.yml`, `nginx.conf` — используются, не удалялись |
| Дубли конфигураций | Не найдены |
| Неиспользуемые frontend-страницы/компоненты | Все файлы в `src/` связаны через router/imports (ручная выборочная проверка + сборка OK) |

---

## 9. Проверки после очистки

| Проверка | Результат |
|----------|-----------|
| Backend-тесты `python -m unittest discover -s tests` | ✅ **108 tests OK** |
| Frontend production build `npm run build` | ✅ Успешно (`tsc -b && vite build`) |
| Frontend type-check | ✅ Через `tsc -b` в составе `npm run build` (отдельного script `type-check` нет) |
| FastAPI import `from app.main import app` | ✅ OK после `pip install -r requirements.txt` |
| Docker compose | ✅ `docker compose config` OK; все 5 сервисов Up (2026-07-14) |
| Docker API `/health` | ✅ `{"status":"ok"}` на `http://localhost:8000/health` |
| Docker frontend (nginx) | ✅ HTTP 200 на `http://localhost/` |
| FastAPI в контейнере `api` | ✅ `AutoExpert NTE System` |
| Volume `./logs:/app/logs` | ✅ `autoexpert.log` доступен в контейнере |
| Запись в `logs/autoexpert.log` | ✅ Подтверждено |
| Генерация DOCX | ✅ Покрыта тестами `test_generate_expert_docx_*`, `test_docx_*` (все прошли) |
| Шаблоны отчётов | ✅ Логика в `app/services/reporting/generate_expert_docx.py` |
| ZIP/RAR, Vision, OCR | ✅ Тесты `test_archive_*`, `test_vision_*` прошли |
| API-маршруты | ✅ Роутер `app/api/v1/router.py` импортируется с FastAPI |

---

## 10. Итоговая статистика

| Показатель | Значение |
|------------|----------|
| Удалено файлов (оценка) | ~12–15 (включая `.pyc` в `__pycache__`) |
| Удалено каталогов | ~14 (`__pycache__` ×9, `autoexpert-frontend/logs`, `uploads`, `worker`, `generated_docs`, `dist` после проверки сборки) |
| Освобождено места (без `storage/`) | ~40 KB (temp DOCX) + кэш Python/TS + dist (~470 KB) |
| Обновлено ссылок в коде | 0 |
| Объектов для ручного решения | 3 (см. §6) |

---

## 11. Ошибки и ограничения

1. **Pre-cleanup commit:** репозиторий не был под Git до начала работ; baseline зафиксирован одним root-commit на `cleanup/project-files`.
2. **FastAPI локально:** требует полный `pip install -r requirements.txt` (проблема окружения, не очистки).
3. **Docker CLI в PowerShell:** `docker` не в PATH по умолчанию; используется `C:\Program Files\Docker\Docker\resources\bin\docker.exe`.

---

*Этот файл — технический отчёт для разработки; не отображается в UI приложения.*
