# AutoExpert NTE System

Система на основании загруженных клиентом документов отвечает на вопросы:

1. **Каковы перечень и характер повреждений транспортного средства потерпевшего?**
2. **Какие повреждения получило транспортное средство потерпевшего при обстоятельствах, указанных в заявлении о страховом случае, документах, оформленных компетентными органами, и в иных документах, содержащих информацию относительно указанных обстоятельств?**

**Запуск:** основной способ — через **Docker** (см. раздел «Запуск в Docker» ниже). Локальный запуск (venv + uvicorn + Celery) — для разработки.

---

## Быстрый старт (клон с GitHub)

```powershell
git clone https://github.com/ericavettorello/autoexpert.git
cd AUTOEXPERT
copy .env.example .env
# Отредактируйте .env: DATABASE_URL, REDIS_URL, SECRET_KEY, PROXYAPI_API_KEY,
# PII_MAPPING_MASTER_KEY (обязателен для внешних AI-запросов; Fernet.generate_key())

docker compose up -d --build
docker compose exec api alembic upgrade head
```

Интерфейс: **http://localhost** · API: **http://localhost:8000** · Swagger: **http://localhost:8000/docs**

> **Обезличивание PII:** перед ProxyAPI все тексты проходят через Secure AI Gateway (`app/services/privacy/`).  
> Задайте `PII_MAPPING_MASTER_KEY` в `.env` (см. `.env.example`). Без ключа AI-шаги с текстом блокируются.  
> Подробности: [`PRIVACY_IMPLEMENTATION_REPORT.md`](PRIVACY_IMPLEMENTATION_REPORT.md).

> **Windows:** если команда `docker` не найдена, добавьте в PATH каталог  
> `C:\Program Files\Docker\Docker\resources\bin` или перезапустите терминал после старта Docker Desktop.

> **Важно:** файл `.env` не хранится в репозитории. Каталог `storage/` с загруженными материалами клиентов тоже не коммитится — создаётся локально при работе.

---

## Запуск в Docker

Рекомендуемый способ запуска (в том числе для переноса на сервер): все сервисы поднимаются контейнерами.

В корне проекта должны быть `Dockerfile` и `docker-compose.yml`.

**Сервисы:**
- **web** — фронтенд (React) + nginx, порт **80** — единая точка входа (интерфейс и проксирование API)
- **api** — backend FastAPI, порт 8000 (изнутри Docker к нему обращается только web)
- **celery** — воркер задач
- **db** — PostgreSQL 15
- **redis** — очередь Celery

**База данных:** в `.env` по умолчанию задано подключение к **вашему PostgreSQL на хосте** (`host.docker.internal:5432`) — контейнеры API и Celery используют существующую БД. Убедитесь, что PostgreSQL на хосте слушает порт 5432 и в нём есть БД `autoexpert`. Если нужна БД только в Docker — в `.env` укажите `postgresql://postgres:123456@db:5432/autoexpert` и примените миграции в контейнере.

**1. Запустить все контейнеры** (включая frontend на порту 80):

```powershell
docker compose up -d --build
```

Первый запуск или после `git pull` с изменениями в коде — используйте **`--build`**, чтобы пересобрать образы `api`, `celery` и `web`.

Для просмотра логов в консоли (без `-d`):

```powershell
docker compose up --build
```

**2. Применить миграции** (один раз после первого запуска или после новых миграций):

```powershell
docker compose exec api alembic upgrade head
```

После запуска:
- **Интерфейс (архив дел, карточка дела):** http://localhost (или http://\<IP-сервера\> на сервере). Доступ к архиву (/cases) и карточкам дел требует **авторизации**: при первом заходе откроется страница входа (/login), можно зарегистрироваться (/register) или войти; после входа запросы к API идут с JWT через nginx.
- **API напрямую** (если нужно): http://localhost:8000

Логи приложения пишутся в каталог `logs/` в корне проекта (том смонтирован в контейнерах).

---

## Просмотр логов

**1. В интерфейсе (по делу)**  
На странице карточки дела **http://localhost/cases/:id** есть блок **«Логи обработки»**: показываются только строки по этому делу (с `[case_id=...]`), есть фильтр по уровню (Все / INFO / WARNING / ERROR). При статусе QUEUED или PROCESSING список обновляется каждые 2–3 секунды. Удобно смотреть этапы и ошибки по одному делу, не выходя из браузера.

**2. Файл логов на диске**  
Все логи пишутся в **`logs/autoexpert.log`** (каталог `logs` в корне проекта). При запуске через Docker файл доступен на хосте (каталог смонтирован в контейнер). Открыть последние 50 строк в PowerShell:

```powershell
Get-Content .\logs\autoexpert.log -Tail 50
```

В реальном времени (аналог `tail -f`):

```powershell
Get-Content .\logs\autoexpert.log -Wait -Tail 20
```

**3. Логи контейнеров Docker**  
Чтобы смотреть вывод приложения (stdout/stderr) из контейнеров:

```powershell
docker compose logs -f api
docker compose logs -f celery
```

В консоль попадает то, что выводится в терминал; в файл `logs/autoexpert.log` пишется то, что настроено в `app/core/logger.py` (в т.ч. сообщения с `[case_id=...]` для блока «Логи обработки» в UI).

---

## Запуск Frontend локально (для разработки)

Если backend уже запущен (Docker или uvicorn) на **http://localhost:8000**, интерфейс можно поднять отдельно:

```powershell
cd autoexpert-frontend
npm install
npm run dev
```

Приложение откроется на **http://localhost:5173** и будет ходить в API по `http://localhost:8000/api/v1`.

Подробнее — в `autoexpert-frontend/README.md`.

---

## Локальный запуск (для разработки)

### Активация виртуального окружения

**PowerShell:**
```powershell
.\.venv\Scripts\Activate.ps1
```
Если появится ошибка про политику выполнения:
```powershell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
```

**CMD:**
```cmd
.venv\Scripts\activate.bat
```

После активации в начале строки появится `(.venv)`.

## Запуск сервера

```powershell
uvicorn app.main:app --reload
```

## Запуск с очередью задач (Celery)

Обработка дел (process) выполняется в фоне через Celery и Redis.

**1. Запустить Redis** (очередь и backend для Celery):

```powershell
redis-server
```

**2. Запустить API** (как обычно):

```powershell
uvicorn app.main:app --reload
```

**3. Запустить Celery worker** (из корня проекта, где лежит папка `app/`):

```powershell
celery -A app.core.celery_app worker --loglevel=info
```

После этого **POST** `/api/v1/cases/{case_id}/process` ставит задачу в очередь; worker подхватывает её и обновляет `status` / `progress` / `error_message` в БД.

В `.env` должна быть переменная (для локальной разработки подойдёт значение по умолчанию):

```
REDIS_URL=redis://localhost:6379/0
```

**GPT Question 1 (ProxyAPI, OpenAI-compatible):** после обработки дела в `result_json` появляется блок `question_1_gpt`. Без ключа шаг не падает: анализ пропускается (`skipped`).

**Damage validation layer:** следующим шагом заполняется `result_json["damage_validation"]` (противоречия, дубли, слабые описания, OCR-артефакты). Ошибка ProxyAPI не роняет pipeline — в блоке будет `error`.

**Vision (фото):** после валидации заполняется `result_json["vision_analysis"]` — только повреждения по кадрам из `photo_sources` (base64 → `image_url`). **Сопоставление фото и текста не делается** (ни с damage_table, ни с GPT Q1); это отдельный будущий этап. При сбое — `error` / `skipped`. Пакеты по 4 кадра (настраивается).

**Question 2 (backend):** после vision в `result_json` добавляются:
- `accident_context` — структура из текстов `circumstance_sources` (GPT / без ключа — заглушка);
- `question_2_analysis` — строки `related` / `not_related` / `undetermined` по повреждениям из Q1 + контекст ДТП + подсказки validation + `vision_analysis`;
- `question_2_final` — `final_answer`, `short_answer`, счётчики. UI не меняется.

```
PROXYAPI_BASE_URL=https://openai.api.proxyapi.ru/v1
PROXYAPI_API_KEY=<ваш_ключ>
PROXYAPI_MODEL=openai/gpt-5.4-mini
# опционально:
# PROXYAPI_TIMEOUT_SECONDS=120
# PROXYAPI_MAX_TEXT_CHARS_PER_DOC=12000
# PROXYAPI_MAX_TOTAL_TEXT_CHARS=50000
# PROXYAPI_MAX_Q2_PROMPT_CHARS=50000
# Температура: основная обычно 0.0–0.2; при невалидном JSON или полной отбраковке normalized_damages — второй запрос
# PROXYAPI_TEMPERATURE_PRIMARY=0.1
# PROXYAPI_TEMPERATURE_FALLBACK=0.3
# PROXYAPI_TEMPERATURE_FALLBACK_ENABLED=true
# PROXYAPI_VISION_MODEL=openai/gpt-5.4-mini
# VISION_MAX_PHOTOS_PER_REQUEST=4
# VISION_MAX_IMAGE_DIMENSION=2048
# VISION_JPEG_QUALITY=85
```

### Миграции и прочее

Если API запущен локально (uvicorn, не Docker), миграции применяйте локально: в `.env` должен быть доступный `DATABASE_URL`, затем `alembic upgrade head`.

Миграция `004_doc_error` добавляет в таблицу `documents` колонку `error_message`. Миграция `006_document_doc_type` добавляет колонку `doc_type` (тип документа для классификации). **Без применения миграций** при открытии списка документов в карточке дела возможна ошибка **500** (GET /documents).

**Если миграции применить не удаётся** (ошибка подключения к БД), колонку можно добавить вручную в pgAdmin. Откройте базу `autoexpert` → Query Tool → выполните скрипт `scripts/add_documents_error_message.sql`.

**Ошибка «no pg_hba.conf entry for host 10.x.x.x» при миграциях:**

- В `app/db/migrations/env.py` для Alembic по умолчанию **`host.docker.internal` заменяется на `127.0.0.1`**, чтобы подключение шло через localhost (такое подключение обычно уже разрешено в `pg_hba.conf`). API/Celery в Docker по-прежнему читают `DATABASE_URL` из `.env` без этой подстановки.
- Отключить подстановку: `ALEMBIC_KEEP_DOCKER_HOST=1` или задайте явный **`ALEMBIC_DATABASE_URL`** (и порт **5433**, если БД только контейнер `db` с пробросом порта):

  ```powershell
  $env:ALEMBIC_DATABASE_URL="postgresql://postgres:123456@127.0.0.1:5433/autoexpert"; alembic upgrade head
  ```

- Либо применяйте миграции из контейнера: `docker compose exec api alembic upgrade head` (внутри сети Compose хост в URL может быть `db` или как в `.env`).

**3. Остановить контейнеры:**

```powershell
docker compose down
```

**Если сборка падает с ошибкой «parent snapshot does not exist»:** очистите кэш сборки и соберите заново без кэша:

```powershell
docker builder prune -af
docker compose build --no-cache
docker compose up -d
```

**Если при сборке «TLS handshake timeout» при обращении к registry-1.docker.io:** Docker не успевает подключиться к Docker Hub. Попробуйте: повторить сборку через несколько минут; отключить VPN или сменить сеть; перезапустить Docker Desktop и снова выполнить `docker compose build --no-cache`.

**Порты:**

| Сервис   | Внутри контейнера | Снаружи (хост) | Назначение              |
|----------|-------------------|----------------|-------------------------|
| API      | 8000              | 8000          | http://localhost:8000   |
| Postgres | 5432              | **5433**       | pgAdmin подключать на 5433 |
| Redis    | 6379              | 6379          | —                       |

**Подключение pgAdmin к БД в Docker:**

- Host: `localhost`
- Port: **5433**
- User: `postgres`
- Password: `123456`
- Database: `autoexpert`

**Если API пишет «User with id 1 not found»:** проверьте, что в `.env` указана та БД, к которой подключаетесь в pgAdmin (при использовании БД на хосте — `host.docker.internal:5432`). Если используете БД только в контейнере `db` (порт 5433), добавьте пользователя: `Get-Content scripts\seed_user.sql -Raw | docker compose exec -T db psql -U postgres -d autoexpert`.

**Клавиши при `docker compose up` (без `-d`):**

- **d** — Detach: уйти в фон, контейнеры продолжают работать.
- **v** — открыть в Docker Desktop.
- **o** — показать конфиг.
- **w** — включить Watch (перезапуск при изменении файлов).

## Архитектура

- **FastAPI (API)** — создаёт дела и записи документов, сохраняет файлы на диск, ставит задачу в очередь `process_case.delay(case_id)`, отдаёт статус по **GET** из Postgres.
- **Celery Worker** — берёт `case_id` из Redis, читает файлы и данные из Postgres, обрабатывает, пишет `status` / `progress` / `error_message` в Postgres.
- **Redis** — очередь задач (broker) и хранение результатов (backend).

## Миграции (Alembic)

Создать миграцию (например, для таблицы cases):

```powershell
alembic revision --autogenerate -m "create cases table"
```

Применить миграции (создаёт/обновляет таблицы в БД):

```powershell
alembic upgrade head
```

Проверить текущую ревизию в БД:

```powershell
alembic current
```

## Адреса для тестирования

| Назначение | URL |
|------------|-----|
| Интерфейс (Docker) | http://localhost |
| API | http://127.0.0.1:8000 |
| Swagger | http://127.0.0.1:8000/docs |
| Health | http://127.0.0.1:8000/health |

---

### Экспорт Word после обработки дела

После статуса **DONE** создаются два файла в `storage/cases/{id}/exports/`:

| Файл | Содержимое | API |
|------|------------|-----|
| `expert_questions_{id}.docx` | **Обязательный:** только ответы по **вопросам 1 и 2** (разделы 1–2, таблица повреждений, источники) | `GET /cases/{id}/export/questions-docx` |
| `expert_result_{id}.docx` | Полный отчёт (титул дела, разделы 1–2, таблица повреждений, источники; без технических сводок и предупреждений pipeline) | `GET /cases/{id}/export/docx` |

Если раньше файл Word «не появлялся» при **DONE**, частая причина — ошибка при `doc.save` (права на `storage`, место на диске): теперь это **не переводит дело в FAILED**, в `result_summary` добавится пометка об ошибке сохранения.

**Почему не было файла:** при **FAILED** пайплайна DOCX не генерируется (нет финального `result_json`). Также нужна миграция `007` для поля `result_questions_docx_path`.

### Vision: одиночные фото и архивы (ZIP/RAR)

Шаг `step_vision_analysis` извлекает кадры из `photo_sources` и архивов `archive_photos`. Результат — `result_json["vision_analysis"]` (структурированный JSON, не DOCX).

- **JPEG/PNG/WebP** — как раньше, по одному файлу на документ.
- **ZIP** — распаковка во временный каталог (лимиты на число файлов и объём), только изображения с расширениями из списка фото; защита от path traversal.
- **RAR** — через пакет `rarfile`; для чтения нужен системный **unrar** (в Docker-образе ставится `unrar-free`). Если инструмента нет, в `vision_analysis.skipped_files` будет честная причина `archive_not_supported`, pipeline не падает.
- **7z** — в текущей сборке не поддерживается (`archive_not_supported`).

---

## Полезные команды Docker

```powershell
docker compose ps
docker compose logs -f api
docker compose logs -f celery
docker compose restart api
docker compose down
docker compose up -d --build
docker compose exec api alembic upgrade head
docker compose exec api alembic current
```

Очистить кэш сборки при ошибках образа:

```powershell
docker builder prune -af
docker compose build --no-cache
docker compose up -d
```

Очистить таблицы дел (осторожно, необратимо):

```powershell
docker compose exec db psql -U postgres -d autoexpert -c "TRUNCATE TABLE cases CASCADE;"
```