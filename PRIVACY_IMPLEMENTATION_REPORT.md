# PRIVACY_IMPLEMENTATION_REPORT — AUTOEXPERT

**Дата:** 2026-07-22  
**Цель:** обязательное локальное обезличивание документов перед отправкой во внешний ИИ (ProxyAPI) и восстановление исходных данных в итоговом DOCX.

---

## 1. Внешние AI-вызовы (найдены и закрыты)

Все сетевые вызовы идут через [`app/services/llm/proxyapi_client.py`](app/services/llm/proxyapi_client.py).  
Прямые вызовы из бизнес-модулей **заменены** на Secure AI Gateway.

| # | Модуль | Было | Стало |
|---|--------|------|-------|
| 1 | `question1_gpt_analysis.py` | `call_proxyapi_chat` | `send_anonymized_chat` |
| 2 | `damage_validation_layer.py` | `call_proxyapi_chat` | `send_anonymized_chat` |
| 3 | `vision_damage_analysis.py` | `call_proxyapi_chat_multimodal` | `redact_image_for_vision` + `send_anonymized_multimodal` |
| 4 | `extract_accident_context.py` | `call_proxyapi_chat` | `send_anonymized_chat` |
| 5 | `question2_damage_matching.py` | `call_proxyapi_chat` | `send_anonymized_chat` |
| 6 | `question2_final_summary.py` | `call_proxyapi_chat` | `send_anonymized_chat` |

**PDF/DOCX как файлы во внешний ИИ не отправляются** (только извлечённый текст и JPEG). Исходные файлы на диске не изменяются.

---

## 2. Где добавлено обезличивание

Каталог [`app/services/privacy/`](app/services/privacy/):

| Файл | Назначение |
|------|------------|
| `pii_crypto.py` | Fernet, `PII_MAPPING_MASTER_KEY` |
| `pii_mapping_store.py` | InMemory + Db store, стабильные метки по `case_id` |
| `pii_anonymizer.py` | `anonymize_text` / `restore_text` / `anonymize_filename` / `anonymize_obj` |
| `pii_validator.py` | Блокировка запроса при остаточном PII |
| `secure_ai_gateway.py` | Единый вход: anonymize → validate → ProxyAPI → restore |
| `pii_image_redactor.py` | Pixel-redaction (лица, QR, госномер-эвристика, OCR-bbox) |

Правило о сохранении меток `***…***` добавляется в system prompt в gateway.

---

## 3. Какие данные маскируются

Уникальные метки вида `***ФИО_1***`, `***АДРЕС_1***`, … (падежные формы: `***ФИО_1_РОД***` и т.п.):

- ФИО, инициалы, роли страхователь/потерпевший  
- адреса  
- телефоны, email  
- паспорт, СНИЛС, ИНН ФЛ, дата рождения  
- банковские реквизиты  
- номер полиса / дела / заявления / документа  
- VIN, госномер  
- имена страховых компаний (эвристика)  
- PII в именах файлов  

**Не маскируются:** марки/модели, детали кузова, стороны (лево/право), зоны удара, описания повреждений.

---

## 4. Таблица соответствий

- Модель: [`app/models/pii_mapping.py`](app/models/pii_mapping.py) → таблица `case_pii_mappings`  
- Миграция: [`010_case_pii_mappings.py`](app/db/migrations/versions/010_case_pii_mappings.py)  
- Поля: `case_id`, `placeholder`, `entity_type`, `encrypted_original_value`, `value_hash`, `created_at`  
- Хранится **только** в backend БД; не в prompt, не во frontend API, не в обычных логах  
- Изоляция по `case_id` (FK + фильтры store)

Для тестов: `PII_USE_MEMORY_STORE=true` (in-memory, без Fernet).

---

## 5. Шифрование

- Алгоритм: **Fernet** (`cryptography`)  
- Ключ: переменная окружения **`PII_MAPPING_MASTER_KEY`**  
- Генерация:  
  `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`  
- Без ключа (и без memory store) gateway поднимает `PrivacyConfigError` — внешний AI-запрос с текстом не уходит  

Ключ описан в [`.env.example`](.env.example). Реальный ключ **не** коммитится.

---

## 6. Vision

Перед Vision:

1. `redact_image_for_vision` создаёт временный JPEG (`ae_redact_*`)  
2. В prompt уходит обезличенный `label` (filename)  
3. После запроса временный файл удаляется (`cleanup_redacted_temp`)  

Redaction: Haar faces, QRCodeDetector, эвристика номерного знака в нижней полосе, OCR-bbox с PII-паттернами. Зоны повреждений кузова намеренно не затираются глобальным blur.

---

## 7. Восстановление и DOCX

- Ответ ProxyAPI восстанавливается в **gateway** до возврата в pipeline (`result_json` для эксперта содержит реальные значения после restore).  
- Дополнительная страховка в [`generate_expert_docx.py`](app/services/reporting/generate_expert_docx.py): `_restore_for_docx(case_id, result_json)` перед сборкой Word.

---

## 8. Логирование

- ProxyAPI: вместо тела ответа логируется только `body_len=…`  
- Gateway/anonymizer: `case_id`, число замен, число сущностей, OK/FAIL валидации — **без** значений PII  
- При `PiiLeakError` в лог пишутся только `kinds` (типы утечек)

---

## 9. Тесты

Файл [`tests/test_pii_privacy.py`](tests/test_pii_privacy.py) — 15 сценариев ТЗ (+ filename).

Обновлены моки Vision-тестов на `send_anonymized_multimodal`.

**Результат:** `python -m unittest discover -s tests` → **124 tests OK**.

Подтверждения тестами:

1. ФИО → метка  
2. Адрес → метка  
3. Телефон / email → метки  
4. Полис / VIN / госномер → метки  
5. Одна сущность = одна метка в деле  
6. Дела изолированы  
7. В AI-payload нет исходных значений  
8. Таблица соответствий не уходит в ИИ  
9. Ответ ИИ восстанавливается  
10. DOCX-текст после restore содержит исходные данные  
11. Описания повреждений сохраняются  
12. Логи gateway без PII  
13. Валидатор блокирует утечку  
14. Q1 использует gateway  
15. Генерация DOCX не ломается  

---

## 10. Подтверждения (итог)

| Утверждение | Статус |
|-------------|--------|
| Внешняя модель получает только обезличенные тексты (и redacted изображения) | Да — через `secure_ai_gateway` + validator |
| Итоговое заключение / DOCX содержит восстановленные исходные данные | Да — restore в gateway + `_restore_for_docx` |
| Mapping не отдаётся frontend и не пишется в логи | Да |
| Существующий анализ Q1/Q2 и DOCX сохраняют работоспособность | Да — 124 теста OK |

---

## 11. Что сделать при деплое

1. Добавить в `.env`:  
   `PII_MAPPING_MASTER_KEY=<Fernet.generate_key()>`  
2. Применить миграцию:  
   `docker compose exec api alembic upgrade head`  
3. Пересобрать api/celery:  
   `docker compose up -d --build api celery`  
4. Установить зависимости образа (`cryptography`, `opencv-python-headless` уже в `requirements.txt`).

---

*Технический отчёт для разработки; не отображается в UI приложения.*
