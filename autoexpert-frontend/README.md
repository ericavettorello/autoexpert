# AutoExpert Frontend

Интерфейс архива дел и карточки дела. React + Vite + TypeScript + Material UI.

## Запуск через Docker (рекомендуется на сервере)

Из **корня проекта AUTOEXPERT**:

```bash
docker compose up
```

Frontend входит в состав композа (сервис `web`), доступен на **http://localhost** (порт 80). Не открывайте порт 5173 — при Docker он не используется. Вход: **http://localhost/login**, регистрация: **http://localhost/register**. Запросы к API идут через тот же хост (nginx проксирует `/api` на backend).

## Локальная разработка

Убедитесь, что backend работает на `http://localhost:8000`.

```bash
npm install
npm run dev
```

Приложение откроется на **http://localhost:5173**.

## Сборка

```bash
npm run build
```

Артефакты в папке `dist/`.

docker compose up
docker compose up -d
docker compose down
docker compose up -d --build

Только пересборка без запуска:
docker compose build

Перезапуск уже запущенных контейнеров
docker compose restart

Перезапуск одного сервиса, например API:
docker compose restart api

Просмотр логов
docker compose logs -f

Только один сервис:
docker compose logs -f api