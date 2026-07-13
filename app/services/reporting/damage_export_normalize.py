"""
Нормализация повреждений для экспорта в DOCX/PDF: короткие описания, отсев калькуляции.

Не меняет сырой damage_table в result_json — используется только при сборке отчёта.
"""

from __future__ import annotations

import re
from collections import Counter, OrderedDict
from typing import Any

from app.core.logger import get_logger
from app.services.parsing.analyze_damage_sources import (
    _canonical_part_key,
    build_headlight_assembly_map,
    consolidate_part_labels,
)
from app.services.reporting.expert_part_normalize import normalize_expert_part_display
from app.services.reporting.export_source_resolve import (
    build_document_id_to_filename,
    resolve_sources_from_question_1_normalized_list,
    sources_list_to_filenames,
)

logger = get_logger(__name__)

_MAX_DESCRIPTION_LEN = 2600

# Обрезка по этим фразам (нижний регистр для поиска)
_DESCRIPTION_STOP_PHRASES: tuple[str, ...] = (
    "итого",
    "итоговый расчет",
    "итоговый расчёт",
    "представлен в таблице",
    "представлено в таблице",
    "с целью установления",
    "в рамках проведенного исследования",
    "в рамках проведённого исследования",
    "экспертом установлено",
    "специалисты пришли к выводу",
    "пришли к выводу",
    "таким образом",
    "илл.",
    "илл ",
    "рис.",
    "рис ",
    "таблица 1",
    "таблица 2",
    "таблица 3",
    "таблица №",
    "расчет стоимости",
    "расчёт стоимости",
    "стоимость восстановительного ремонта",
    "восстановительного ремонта в сумме",
    "калькуляция",
    "код запчасти",
    "артикул",
    "анализ показал",
    "в рассматриваемом случае",
    "причинно-следственной связи",
)

# Удаляем целиком вхождения (регистронезависимо)
_JUNK_LINE_RES = (
    re.compile(r"илл\.\s*[\d–\-—]+\s*(?:и|,)?\s*[\d–\-—]*", re.IGNORECASE),
    re.compile(r"рис\.\s*[\d–\-—]+", re.IGNORECASE),
    re.compile(r"таблица\s*№?\s*\d+", re.IGNORECASE),
)

# Денежные суммы: 123 456,78 или 197 713.00
_MONEY_RE = re.compile(
    r"\d{1,3}(?:[\s\u00a0]\d{3})+[\.,]\d{2}\b|\b\d+[\.,]\d{2}\s*(?:руб|₽)?",
    re.IGNORECASE,
)

# Калькуляционные / OEM коды (латиница+цифры, длина >= 5)
_PART_CODE_RE = re.compile(r"\b[A-Z0-9]{2}\d[A-Z0-9\-]{3,}\b|\b\d[A-Z0-9]{4,}[A-Z0-9\-]*\b")

# Слишком общие наименования без уточнения (одно слово или короткая фраза)
_TOO_GENERIC_PARTS = frozenset(
    {
        "дверь",
        "молдинг",
        "облицовка",
        "стекло",
        "накладка",
        "панель",
        "деталь",
        "элемент",
        "узел",
    }
)

_DAMAGE_STEMS = (
    "деформ",
    "вмятин",
    "царапин",
    "скол",
    "трещин",
    "разруш",
    "потерт",
    "лкп",
    "окрас",
    "вытяж",
    "корроз",
    "излом",
    "смещен",
    "отрыв",
    "дефект",
    "поврежден",
)


def _clean_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


# --- clean_damage_description: постобработка текста описания (DOCX/PDF) ---

# Концы строк — явные обрывы OCR / склейки (нижний регистр для сравнения)
_INCOMPLETE_TAIL_PHRASES: tuple[str, ...] = (
    "следы некачественного",
    "частично разрушение ремонтного",
    "разрушение ремонтного",
    "в материалах также",
    "частично",
)

# Последнее слово похоже на незавершённый фрагмент — отрезаем вместе с хвостом
_INCOMPLETE_TRAILING_WORDS: frozenset[str] = frozenset(
    {
        "ремонтного",
        "некачественного",
        "также",
        "некачественной",
        "некачественных",
    }
)

_DAMAGE_HEADS_REPEAT: tuple[str, ...] = (
    "деформация",
    "деформации",
    "потертости",
    "потертость",
    "разрушение",
    "вмятина",
    "вмятины",
    "царапины",
    "царапина",
    "сколы",
    "скол",
    "трещина",
    "трещины",
    "коррозия",
    "коррозии",
)


def _find_word_positions(text: str, word_lower: str) -> list[int]:
    """Индексы начала целого слова word_lower в text (регистронезависимо)."""
    low = text.lower()
    wl = word_lower.lower()
    n = len(wl)
    positions: list[int] = []
    start = 0
    while True:
        idx = low.find(wl, start)
        if idx == -1:
            break
        before = low[idx - 1] if idx > 0 else " "
        after_ch = low[idx + n] if idx + n < len(low) else " "
        if before.isalnum() or (after_ch.isalnum() and after_ch not in ".,;"):
            start = idx + 1
            continue
        positions.append(idx)
        start = idx + n
    return positions


def _step_a_normalize_whitespace_and_hyphens(text: str) -> str:
    t = (text or "").replace("\xa0", " ")
    t = re.sub(r"-\s*\n\s*", "", t)
    t = re.sub(r"\n+", " ", t)
    t = _clean_spaces(t)
    t = re.sub(r"^[\s,;:\-–—\.]+", "", t)
    t = re.sub(r"[\s,;:\-–—\.]+$", "", t)
    t = re.sub(r"[–—\-]{2,}", "—", t)
    return _clean_spaces(t)


def _collapse_slash_duplicate_choice(text: str) -> str:
    """«слом/разрушение слом; ...» → одна формулировка до разделителя."""
    t = text.strip()
    m = re.match(r"^([\wа-яА-ЯёЁ]+)/([\wа-яА-ЯёЁ]+)\s+", t)
    if not m:
        return t
    a, b = m.group(1), m.group(2)
    rest = t[m.end() :]
    ra, rb = a.lower(), b.lower()
    r0 = rest.lower()
    for choice, rc in ((a, ra), (b, rb)):
        if r0.startswith(rc + " ") or r0.startswith(rc + ";") or r0.startswith(rc + ","):
            return f"{choice}{rest[len(choice) :]}"
    return t


def _dedupe_immediate_repeated_word_groups(text: str, max_n: int = 4) -> str:
    """«деформация деформация с …» → одна группа слов в начале."""
    words = text.split()
    changed = True
    while changed and len(words) >= 2:
        changed = False
        for n in range(min(max_n, len(words) // 2), 0, -1):
            if words[:n] == words[n : 2 * n]:
                words = words[n:]
                changed = True
                break
    return _clean_spaces(" ".join(words))


def _normalize_absence_phrase(text: str) -> str:
    low = text.lower().strip()
    if low.startswith("отсутствие отсутствует"):
        rest = text[len("отсутствие отсутствует") :].strip()
        return ("отсутствует " + rest).strip() if rest else "отсутствует"
    return text


def _collapse_repeated_damage_head(text: str) -> str:
    """
    Повтор того же типа повреждения: «деформация и … лкп деформация с изгибом…»
    → основная часть с второго вхождения + при необходимости «; нарушение лакокрасочного покрытия».
    """
    t = text.strip()
    if not t:
        return t
    for h in _DAMAGE_HEADS_REPEAT:
        positions = _find_word_positions(t, h)
        if len(positions) < 2:
            continue
        p0, p1 = positions[0], positions[1]
        h_len = len(h)
        if p0 != 0:
            continue
        h_orig = t[p0 : p0 + h_len]
        mid = t[p0 + h_len : p1].strip()
        tail = t[p1 + h_len :].strip()
        if not tail:
            continue
        main = f"{h_orig} {tail}".strip()
        extra = ""
        mid_l = mid.lower()
        if (
            re.search(r"нарушени[ея]", mid_l)
            and re.search(r"лакокрасочного|покрыти|лкп", mid_l)
        ):
            extra = "; нарушение лакокрасочного покрытия"
        elif re.search(r"\bлкп\b", mid_l) and "наруш" not in main.lower():
            extra = "; нарушение ЛКП"
        return _clean_spaces(main + extra)
    return t


def _trim_incomplete_tail_phrases(text: str) -> str:
    t = text.strip()
    if not t:
        return t
    changed = True
    while changed:
        changed = False
        t_stripped = t.rstrip(" .,;—-")
        tl = t_stripped.lower()
        for phrase in _INCOMPLETE_TAIL_PHRASES:
            pl = phrase.lower()
            if tl.endswith(pl):
                idx = tl.rfind(pl)
                if idx != -1:
                    t = t_stripped[:idx].rstrip(" ,.;—-")
                    changed = True
                    break
    return _clean_spaces(t)


def _trim_incomplete_trailing_words(text: str) -> str:
    """Убираем 1–3 последних «оборванных» слова (ремонтного, некачественного, …)."""
    t = text.strip()
    if not t:
        return t
    # убираем висячие предлоги/союзы в конце
    t = re.sub(r"\s+(и|а|но|с|со|к|ко|в|во|на|по|для|при)\s*$", "", t, flags=re.IGNORECASE)
    t = _clean_spaces(t)
    words = re.split(r"(\s+)", t)
    # words чередуются слово / пробел — упростим: только токены
    tokens = [w for w in words if w and not w.isspace()]
    while tokens:
        lw = tokens[-1].lower().strip(".,;:!?—-")
        if lw in _INCOMPLETE_TRAILING_WORDS or lw == "частично":
            tokens.pop()
            continue
        # «… разрушение ремонтного» — два последних слова
        if len(tokens) >= 2:
            w1, w2 = tokens[-2].lower().strip(".,;:!?—-"), lw
            if w1 == "разрушение" and w2 == "ремонтного":
                tokens.pop()
                tokens.pop()
                continue
            if w1 == "частично" and w2 == "разрушение":
                tokens.pop()
                tokens.pop()
                continue
        break
    return _clean_spaces(" ".join(tokens))


def _remove_adjacent_duplicate_clauses(text: str) -> str:
    parts = [p.strip() for p in text.split(";") if p.strip()]
    if len(parts) < 2:
        return text
    out: list[str] = []
    prev_k: str | None = None
    for p in parts:
        k = p.lower()
        if k == prev_k:
            continue
        out.append(p)
        prev_k = k
    return "; ".join(out)


def _collapse_duplicate_word_spans(text: str, min_words: int = 2, max_words: int = 6) -> str:
    """Подряд одинаковые фрагменты из 2–6 слов: оставить одно вхождение."""
    words = text.split()
    if len(words) < min_words * 2:
        return text
    changed = True
    while changed:
        changed = False
        for n in range(max_words, min_words - 1, -1):
            if len(words) < n * 2:
                continue
            if words[:n] == words[n : 2 * n]:
                words = words[n:]
                changed = True
                break
            for i in range(1, len(words) - 2 * n + 1):
                if words[i : i + n] == words[i + n : i + 2 * n]:
                    words = words[: i + n] + words[i + 2 * n :]
                    changed = True
                    break
            if changed:
                break
    return _clean_spaces(" ".join(words))


# Вводные / служебные слова в колонке «Описание повреждений» (DOCX).
_SERVICING_DAMAGE_WORDS_RE = re.compile(
    r"(?iu)\b(?:"
    r"повреждения|повреждение|поврежден|повреждена|повреждено|повреждены|"
    r"имеются|имеется|выявлены|выявлено|установлены|установлено"
    r")\b"
)

# «повреждения:» / «повреждения —» в начале фрагмента или после «;»
_LEADING_DAMAGE_LABEL_RE = re.compile(
    r"(?iu)(?:^|[;]\s*)\s*(?:повреждения|повреждение)\s*(?:[:—\-]|\s+-\s+)\s*"
)

# То же в середине текста (оставляем один пробел)
_MID_DAMAGE_LABEL_CONSTRUCT_RE = re.compile(
    r"(?iu)\b(?:повреждения|повреждение)\s*(?:[:—\-]|\s+-\s+)\s*"
)


def _normalize_comma_glue(text: str) -> str:
    t = re.sub(r"\s*,\s*", ", ", text.strip())
    t = re.sub(r",\s*,+", ", ", t)
    t = re.sub(r"^\s*,+\s*", "", t)
    t = re.sub(r"\s*,+\s*$", "", t)
    t = re.sub(r",\s*;", ";", t)
    t = re.sub(r";\s*,", ";", t)
    return _clean_spaces(t)


def _dedupe_adjacent_word_tokens(text: str) -> str:
    """Подряд одинаковые слова (без учёта регистра) — одно вхождение."""
    tokens = text.split()
    if len(tokens) < 2:
        return text
    out: list[str] = []
    for tok in tokens:
        core = re.sub(r"^[,;]+|[,;:!?]+$", "", tok).lower().strip("—-–")
        if out and core:
            prev = (
                re.sub(r"^[,;]+|[,;:!?]+$", "", out[-1]).lower().strip("—-–")
            )
            if core == prev:
                continue
        out.append(tok)
    return _clean_spaces(" ".join(out))


def _strip_servicing_words_inner(text: str) -> str:
    t = text.strip()
    if not t:
        return t
    # Фрагменты через «;» — у каждого снимаем ведущее «повреждения:» / «повреждения —»
    if ";" in t:
        chunks = [c.strip() for c in t.split(";") if c.strip()]
        fixed: list[str] = []
        for c in chunks:
            c2 = _LEADING_DAMAGE_LABEL_RE.sub("", c)
            if c2 != c:
                c2 = c2.lstrip()
            else:
                c2 = re.sub(
                    r"(?iu)^\s*(?:повреждения|повреждение)\s*(?:[:—\-]|\s+-\s+)\s*",
                    "",
                    c,
                ).strip()
            if c2:
                fixed.append(c2)
        t = "; ".join(fixed)
    else:
        t2 = _LEADING_DAMAGE_LABEL_RE.sub("", t)
        if t2 == t:
            t2 = re.sub(
                r"(?iu)^\s*(?:повреждения|повреждение)\s*(?:[:—\-]|\s+-\s+)\s*",
                "",
                t,
            ).strip()
        else:
            t2 = t2.lstrip()
        t = t2
    t = _MID_DAMAGE_LABEL_CONSTRUCT_RE.sub(" ", t)
    for _ in range(4):
        t2 = _SERVICING_DAMAGE_WORDS_RE.sub(" ", t)
        t2 = _clean_spaces(t2)
        if t2 == t:
            break
        t = t2
    t = _normalize_comma_glue(t)
    t = _dedupe_adjacent_word_tokens(t)
    t = _dedupe_immediate_repeated_word_groups(t)
    return _clean_spaces(t)


def strip_servicing_words_damage_description(text: str) -> str:
    """
    Убирает вводные и служебные слова («повреждения:», «имеются», «повреждена» и т.д.)
    до смыслового описания типа повреждения. Если после очистки строка пустая — возвращает исходную.
    Вызывается из clean_damage_description и finalize_damage_description (перед DOCX).
    """
    original = _clean_spaces(str(text or ""))
    if not original or original in ("-", "—"):
        return original
    stripped = _strip_servicing_words_inner(original)
    stripped = _clean_spaces(stripped)
    if not stripped or not stripped.strip(".,;—-– "):
        return original
    return stripped


def clean_damage_description(text: str) -> str:
    """
    Постобработка описания повреждения для итогового отчёта (порядок шагов фиксирован).

    0) служебные вводные (повреждения:, имеются, …) — strip_servicing_words_damage_description.
    А) пробелы, переносы, склейка через дефис+перенос, лишние тире.
    Б) повтор начала («деформация деформация…»), «отсутствие отсутствует», слом/разрушение + дубль.
    В) смысловой дубль типа повреждения (два вхождения одного заголовка).
    Г) обрезка оборванных хвостов (эвристики + незавершённые слова).
    Д) финально: соседние дубли по «;», подряд повторяющиеся span-слова, снова пробелы.
    """
    if text is None:
        return ""
    raw_in = str(text).strip()
    if not raw_in or raw_in in ("-", "—"):
        return raw_in

    raw_in = strip_servicing_words_damage_description(raw_in)

    t = _step_a_normalize_whitespace_and_hyphens(raw_in)
    t = _normalize_absence_phrase(t)
    t = _collapse_slash_duplicate_choice(t)
    t = _dedupe_immediate_repeated_word_groups(t)
    t = _collapse_repeated_damage_head(t)
    t = _step_a_normalize_whitespace_and_hyphens(t)
    t = _trim_incomplete_tail_phrases(t)
    t = _trim_incomplete_trailing_words(t)
    t = _remove_adjacent_duplicate_clauses(t)
    t = _collapse_duplicate_word_spans(t)
    t = _step_a_normalize_whitespace_and_hyphens(t)

    if not t:
        return "-"
    # не заканчиваться на одиночную букву/цифру
    if len(t) == 1 and not t.isalnum():
        return "-"
    return t


def _split_russian_enum_fragment(body: str) -> list[str]:
    """«A, B и C» или «A, B, C» → список элементов."""
    s = body.strip()
    if not s:
        return []
    if " и " in s:
        left, right = s.rsplit(" и ", 1)
        items = [x.strip() for x in left.split(",") if x.strip()]
        r = right.strip()
        if r:
            items.append(r)
        return items
    return [x.strip() for x in s.split(",") if x.strip()]


def _join_russian_enum(items: list[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " и " + items[-1]


def dedupe_question2_enumeration(text: str) -> str:
    """
    Убирает полные дубли в перечислениях ответа по разделу 2 (порядок сохраняется).
    Обрабатывает: повторяющиеся предложения через «;», блоки «В их числе: …», «Примеры: …».
    """
    if not text or not str(text).strip():
        return text
    t = _clean_spaces(str(text))

    parts = [p.strip() for p in t.split(";") if p.strip()]
    if len(parts) > 1:
        seen: set[str] = set()
        uniq: list[str] = []
        for p in parts:
            k = p.lower()
            if k in seen:
                continue
            seen.add(k)
            uniq.append(p)
        t = "; ".join(uniq)

    def _dedupe_label_list(m: re.Match[str]) -> str:
        label = m.group(1)
        body = m.group(2).strip()
        closing = m.group(3) or ""
        items = _split_russian_enum_fragment(body)
        if len(items) < 2:
            return m.group(0)
        seen_i: set[str] = set()
        out_i: list[str] = []
        for it in items:
            k = it.lower()
            if k in seen_i:
                continue
            seen_i.add(k)
            out_i.append(it)
        if len(out_i) == len(items):
            return m.group(0)
        new_body = _join_russian_enum(out_i)
        return f"{label} {new_body}{closing}"

    t = re.sub(
        r"(В их числе:|в их числе:|Примеры:|примеры:)\s*([^\.;\n]+?)(\.)",
        _dedupe_label_list,
        t,
    )

    # Полные дубли предложений (разделитель — точка + пробел перед заглавной)
    chunks = re.split(r"(?<=[.!?])\s+(?=[А-ЯЁ(«\"])", t)
    if len(chunks) > 1:
        seen_s: set[str] = set()
        out_s: list[str] = []
        for c in chunks:
            c = c.strip()
            if not c:
                continue
            k = c.lower()
            if k in seen_s:
                continue
            seen_s.add(k)
            out_s.append(c)
        t = " ".join(out_s)

    return _clean_spaces(t)


def normalize_damage_description(text: str, max_len: int = _MAX_DESCRIPTION_LEN) -> str:
    """
    Жёсткая очистка описания повреждения для колонки отчёта: без расчётов, кодов, аналитики.
    """
    if not text or str(text).strip() in ("-", "—"):
        return "-"
    t = _clean_spaces(str(text))
    low = t.lower()

    cut = len(t)
    for phrase in _DESCRIPTION_STOP_PHRASES:
        idx = low.find(phrase)
        if idx != -1 and idx < cut:
            cut = idx
    if cut < len(t):
        t = _clean_spaces(t[:cut])
        low = t.lower()

    for rx in _JUNK_LINE_RES:
        t = rx.sub(" ", t)
    t = _MONEY_RE.sub(" ", t)
    t = _PART_CODE_RE.sub(" ", t)
    # длинные «хвосты» из цифр
    t = re.sub(r"\b\d{4,}\b", " ", t)
    t = _clean_spaces(t)

    # дедуп фрагментов через «;»
    parts = [p.strip() for p in t.split(";") if p.strip()]
    if len(parts) > 1:
        seen: set[str] = set()
        uniq: list[str] = []
        for p in parts:
            k = p.lower()
            if k in seen:
                continue
            seen.add(k)
            uniq.append(p)
        t = "; ".join(uniq)
    else:
        t = t

    t = clean_damage_description(t)
    if not t or t == "-":
        return "-"

    if max_len and len(t) > max_len:
        chunk = t[:max_len]
        if " " in chunk:
            chunk = chunk.rsplit(" ", 1)[0]
        t = _clean_spaces(chunk)
        if len(t) < 8 and len(text) > max_len:
            t = _clean_spaces(text[:max_len])
        t = _trim_incomplete_tail_phrases(t)
        t = _trim_incomplete_trailing_words(t)
        t = _clean_spaces(t)

    if not t:
        return "-"
    return t


def _text_has_damage_signal(s: str) -> bool:
    n = s.lower()
    return any(st in n for st in _DAMAGE_STEMS) or any(
        w in n for w in ("лкп", "грунт", "шпакл", "шпатл")
    )


def looks_like_calculation_or_junk_row(part_name: str, description: str) -> bool:
    """
    Строка похожа на позицию калькуляции / мусор, а не на описание осмотра.
    """
    combined = _clean_spaces(f"{part_name} {description}").lower()
    if not combined or combined == "-":
        return True

    if re.search(r"\b(?:итого|всего|к\s*оплате|сумма\s*ндс)\b", combined):
        return True

    digit_count = sum(1 for c in combined if c.isdigit())
    alnum = sum(1 for c in combined if c.isalnum())
    if alnum > 15 and digit_count / max(alnum, 1) > 0.35:
        if not _text_has_damage_signal(combined):
            return True

    if _MONEY_RE.search(description or "") and not _text_has_damage_signal(description or ""):
        return True

    if len(_PART_CODE_RE.findall(combined)) >= 2 and not _text_has_damage_signal(description or ""):
        return True

    # только коды/цифры
    letters = sum(1 for c in combined if "а" <= c <= "я" or "a" <= c <= "z")
    if letters < 8 and digit_count > 10:
        return True

    return False


def _is_part_too_generic_for_export(part: str) -> bool:
    p = _clean_spaces(part).lower()
    if not p or p in ("—", "-", "не определена"):
        return True
    words = [w for w in re.split(r"\s+", p) if w]
    if len(words) == 1 and p in _TOO_GENERIC_PARTS:
        return True
    if len(words) == 1 and len(p) <= 10 and p in _TOO_GENERIC_PARTS:
        return True
    return False


def _classify_export_row_filter(
    part: str, desc: str, *, raw_table_path: bool
) -> tuple[bool, str | None]:
    """
    True + причина, если строку нельзя включать в таблицу DOCX.
    Для сырой damage_table действует более строгое правило по длине описания для «общих» деталей.
    """
    if looks_like_calculation_or_junk_row(part, desc):
        return True, "weak_or_noise"
    if raw_table_path:
        if _is_part_too_generic_for_export(part) and len(desc) < 25:
            return True, "invalid_part"
        if desc == "-" and not _text_has_damage_signal(part):
            return True, "empty_description"
    else:
        if _is_part_too_generic_for_export(part) and not _text_has_damage_signal(desc):
            return True, "invalid_part"
        if (not desc or desc in ("-", "—")) and not _text_has_damage_signal(part):
            return True, "empty_description"
    return False, None


def _export_drop_record(
    *,
    source_filename: str,
    original_part_name: str,
    original_damage_description: str,
    drop_reason: str,
    export_source: str,
    merged_into_row_no: int | None = None,
) -> dict[str, Any]:
    return {
        "source_filename": source_filename,
        "original_part_name": original_part_name,
        "original_damage_description": original_damage_description,
        "drop_reason": drop_reason,
        "merged_into_row_no": merged_into_row_no,
        "stage": "export_filter",
        "export_source": export_source,
    }


def _merge_export_rows_bucket(
    rows: list[dict[str, Any]],
    branch: str,
    merged_into_row_no: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """
    Объединяет строки одной детали и одного класса отнесения к ДТП: одна деталь — одна строка,
    все повреждения и источники склеиваются без дублей.
    """
    drops: list[dict[str, Any]] = []
    if not rows:
        raise ValueError("merge bucket: пустой список строк")
    if len(rows) == 1:
        m = dict(rows[0])
        m.pop("_dtp_class", None)
        m.pop("_export_branch", None)
        return m, drops

    descs_ordered: list[str] = []
    seen_d: set[str] = set()
    raws_ordered: list[str] = []
    seen_r: set[str] = set()
    sources: list[str] = []
    seen_sf: set[str] = set()
    export_photos: list[str] = []
    seen_ph: set[str] = set()

    for i, row in enumerate(rows):
        d = str(row.get("damage_description") or "").strip()
        if d and d not in ("-", "—"):
            dk = d.lower()
            if dk not in seen_d:
                seen_d.add(dk)
                descs_ordered.append(d)
        raw = str(row.get("_damage_description_raw") or "").strip()
        if raw:
            rk = raw.lower()
            if rk not in seen_r:
                seen_r.add(rk)
                raws_ordered.append(raw)
        sfl = row.get("source_filenames")
        if isinstance(sfl, list):
            for x in sfl:
                xs = str(x).strip() if x else ""
                if xs and xs not in seen_sf:
                    seen_sf.add(xs)
                    sources.append(xs)
        sf = str(row.get("source_filename") or "").strip()
        if sf and sf not in seen_sf:
            seen_sf.add(sf)
            sources.append(sf)
        ep = row.get("export_photo_filenames")
        if isinstance(ep, list):
            for x in ep:
                xs = str(x).strip() if x else ""
                if xs and xs not in seen_ph:
                    seen_ph.add(xs)
                    export_photos.append(xs)

        if i > 0:
            drops.append(
                _export_drop_record(
                    source_filename=str(row.get("source_filename") or ""),
                    original_part_name=str(row.get("part_name") or ""),
                    original_damage_description=str(row.get("_damage_description_raw") or ""),
                    drop_reason="merged_same_part",
                    export_source=branch,
                    merged_into_row_no=merged_into_row_no,
                )
            )

    joined = "; ".join(descs_ordered)
    joined = clean_damage_description(joined) if joined else "-"
    if not joined or joined == "-":
        joined = normalize_damage_description("; ".join(descs_ordered)) if descs_ordered else "-"

    merged: dict[str, Any] = dict(rows[0])
    merged["damage_description"] = joined
    merged["_damage_description_raw"] = " | ".join(raws_ordered) if raws_ordered else str(
        rows[0].get("_damage_description_raw") or ""
    )
    merged["source_filenames"] = sources
    if export_photos:
        merged["export_photo_filenames"] = export_photos
    else:
        merged.pop("export_photo_filenames", None)

    names = [str(r.get("part_name") or "").strip() for r in rows]
    best = max(names, key=len) if names else ""
    if best:
        merged["part_name"] = best[:200]

    ec = str(merged.get("expert_comment") or "-")
    for r in rows[1:]:
        e2 = str(r.get("expert_comment") or "").strip()
        if e2 and e2 not in ("-", "—") and e2 != ec:
            merged["expert_comment"] = (ec + "; " + e2)[:500] if ec not in ("-", "—") else e2[:500]
            break

    merged.pop("_dtp_class", None)
    merged.pop("_export_branch", None)
    return merged, drops


def _iter_export_candidates(result_json: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """
    Кандидаты в таблицу вопроса 1 (тот же приоритет, что у финального экспорта).
    Возвращает (ветка, список словарей с part_name, damage_description_raw, source_filename, …).
    """
    q1g = result_json.get("question_1_gpt") or {}
    q1a = result_json.get("question_1_analysis") or {}
    raw_table = result_json.get("damage_table") or {}
    raw_rows = raw_table.get("rows") or []

    if (
        isinstance(q1g, dict)
        and not q1g.get("error")
        and not q1g.get("skipped")
        and isinstance(q1g.get("normalized_damages"), list)
        and q1g["normalized_damages"]
    ):
        out: list[dict[str, Any]] = []
        id_map = build_document_id_to_filename(result_json)
        nd_src = q1a.get("normalized_damages") if isinstance(q1a, dict) else None
        nd_list: list[dict[str, Any]] = nd_src if isinstance(nd_src, list) else []
        for item in q1g["normalized_damages"]:
            if not isinstance(item, dict):
                continue
            part = _clean_spaces(str(item.get("part") or ""))
            dt = _clean_spaces(str(item.get("damage_type") or ""))
            desc_extra = _clean_spaces(str(item.get("description") or ""))
            desc_raw = _clean_spaces(f"{dt} {desc_extra}".strip())
            src_fn = (
                resolve_sources_from_question_1_normalized_list(
                    part, desc_raw, nd_list, id_map
                )
                if nd_list
                else []
            )
            out.append(
                {
                    "part_name": part,
                    "damage_description_raw": desc_raw,
                    "source_filename": "",
                    "source_filenames": src_fn,
                    "expert_comment": "-",
                }
            )
        if out:
            return "question_1_gpt", out

    nd = q1a.get("normalized_damages") if isinstance(q1a, dict) else None
    if isinstance(nd, list) and nd:
        out2: list[dict[str, Any]] = []
        id_map = build_document_id_to_filename(result_json)
        for item in nd:
            if not isinstance(item, dict):
                continue
            part = _clean_spaces(str(item.get("part") or ""))
            dmg_type = _clean_spaces(str(item.get("damage_type") or ""))
            descs = item.get("descriptions") or []
            if isinstance(descs, list) and descs:
                desc_raw = "; ".join(_clean_spaces(str(d)) for d in descs if d)
            else:
                desc_raw = dmg_type
            src_fn = sources_list_to_filenames(item.get("sources"), id_map)
            out2.append(
                {
                    "part_name": part,
                    "damage_description_raw": desc_raw,
                    "source_filename": "",
                    "source_filenames": src_fn,
                    "expert_comment": "-",
                }
            )
        if out2:
            return "question_1_analysis", out2

    out3: list[dict[str, Any]] = []
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        part = _clean_spaces(str(row.get("part_name") or ""))
        desc_raw = str(row.get("damage_description") or "")
        sfn_raw = row.get("source_filenames")
        source_filenames: list[str] = []
        if isinstance(sfn_raw, list):
            source_filenames = [str(x).strip() for x in sfn_raw if x and str(x).strip()]
        arch_mem = str(row.get("archive_member_name") or "").strip() or None
        out3.append(
            {
                "part_name": part,
                "damage_description_raw": desc_raw,
                "source_filename": str(row.get("source_filename") or ""),
                "source_filenames": source_filenames,
                "archive_member_name": arch_mem,
                "document_id": row.get("document_id"),
                "expert_comment": str(row.get("expert_comment") or "-"),
            }
        )
    return "damage_table", out3


def _build_export_damage_rows_internal(
    result_json: dict[str, Any],
) -> tuple[str, int, list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Ветка экспорта, число кандидатов до фильтров, итоговые строки (со служебными _полями),
    список отброшенных на этапе export_filter (включая duplicate).
    """
    branch, candidates = _iter_export_candidates(result_json)
    raw_table_path = branch == "damage_table"
    export_drops: list[dict[str, Any]] = []
    passed: list[dict[str, Any]] = []

    for c in candidates:
        part = c.get("part_name") or ""
        raw_desc = c.get("damage_description_raw") or ""
        desc = normalize_damage_description(str(raw_desc))
        drop, reason = _classify_export_row_filter(part, desc, raw_table_path=raw_table_path)
        if drop and reason:
            export_drops.append(
                _export_drop_record(
                    source_filename=str(c.get("source_filename") or ""),
                    original_part_name=part,
                    original_damage_description=str(raw_desc),
                    drop_reason=reason,
                    export_source=branch,
                )
            )
            continue
        pk = _canonical_part_key(part)
        sfc = c.get("source_filenames")
        passed.append(
            {
                "part_name": part[:200],
                "damage_description": desc,
                "expert_comment": str(c.get("expert_comment") or "-")[:500],
                "source_filename": str(c.get("source_filename") or ""),
                "source_filenames": list(sfc) if isinstance(sfc, list) else [],
                "archive_member_name": str(c.get("archive_member_name") or "").strip() or None,
                "document_id": c.get("document_id"),
                "_part_key": pk,
                "_damage_description_raw": str(raw_desc),
                "_export_branch": branch,
            }
        )

    for c in passed:
        c["part_name"] = normalize_expert_part_display(str(c.get("part_name") or ""))
    _plabels = [str(c.get("part_name") or "").strip() for c in passed if c.get("part_name")]
    _puni = consolidate_part_labels(_plabels)
    for c in passed:
        pn0 = str(c.get("part_name") or "").strip()
        if pn0 and pn0 in _puni:
            c["part_name"] = _puni[pn0][:200]

    _plabels2 = [str(c.get("part_name") or "").strip() for c in passed if c.get("part_name")]
    _phl = build_headlight_assembly_map(_plabels2)
    for c in passed:
        pn0 = str(c.get("part_name") or "").strip()
        if pn0 and pn0 in _phl:
            c["part_name"] = _phl[pn0][:200]

    # Нормализация наименований деталей и объединение: одна деталь = одна строка (все повреждения вместе).
    # Класс «относится к ДТП / нет» задаётся уже по объединённой строке, чтобы деталь не дублировалась в блоках 1 и 2.
    norm_passed: list[dict[str, Any]] = []
    for r in passed:
        pn = normalize_expert_part_display(str(r.get("part_name") or ""))
        pk2 = _canonical_part_key(pn) or str(r.get("_part_key") or "")
        norm_passed.append(
            {
                **r,
                "part_name": pn[:200] if pn else str(r.get("part_name") or "")[:200],
                "_part_key": pk2,
            }
        )

    buckets: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    for r in norm_passed:
        pk_only = str(r.get("_part_key") or "")
        if pk_only not in buckets:
            buckets[pk_only] = []
        buckets[pk_only].append(r)

    final_rows: list[dict[str, Any]] = []
    for _pk_only, group in buckets.items():
        rn = len(final_rows) + 1
        merged, m_drops = _merge_export_rows_bucket(group, branch, rn)
        final_rows.append(merged)
        export_drops.extend(m_drops)

    return branch, len(candidates), final_rows, export_drops


def compute_damage_metrics(result_json: dict[str, Any]) -> dict[str, Any]:
    """
    Согласованные счётчики и трассировка для result_json (диагностика, без скрытых потерь строк).
    """
    raw_rows = (result_json.get("damage_table") or {}).get("rows") or []
    raw_extracted_count = len(raw_rows)

    q1a = result_json.get("question_1_analysis") or {}
    nd = q1a.get("normalized_damages") if isinstance(q1a, dict) else None
    merge_drop_trace: list[dict[str, Any]] = list(
        (q1a.get("merge_drop_trace") or []) if isinstance(q1a, dict) else []
    )
    if isinstance(nd, list):
        normalized_count = len(nd)
    else:
        normalized_count = raw_extracted_count

    branch, export_candidates_count, final_rows, export_drops = _build_export_damage_rows_internal(
        result_json
    )
    final_docx_count = len(final_rows)

    dropped_damage_rows: list[dict[str, Any]] = list(merge_drop_trace) + list(export_drops)
    reason_counter = Counter(str(d.get("drop_reason") or "unknown") for d in dropped_damage_rows)

    raw_before_merge = 0
    if isinstance(q1a, dict) and isinstance(q1a.get("summary"), dict):
        raw_before_merge = int(q1a["summary"].get("raw_row_count_before_merge") or 0)
    if raw_before_merge <= 0:
        raw_before_merge = raw_extracted_count

    merged_traced = len(merge_drop_trace)
    dropped_export_only = len(export_drops)

    damage_counts: dict[str, Any] = {
        "raw_extracted_count": raw_extracted_count,
        "normalized_count": normalized_count,
        "raw_row_count_before_question_1_merge": raw_before_merge,
        "question_1_merge_drop_count": merged_traced,
        "export_source_branch": branch,
        # Явные имена для UI / result_summary (дублируют ветку и счётчики выше)
        "export_source": branch,
        "extracted_raw_count": raw_extracted_count,
        "exported_table_count": final_docx_count,
        "export_candidates_before_filter": export_candidates_count,
        "final_docx_count": final_docx_count,
        "dropped_count": len(dropped_damage_rows),
        "dropped_at_export_filters": dropped_export_only,
        "drop_reasons": dict(sorted(reason_counter.items())),
    }

    return {
        "damage_counts": damage_counts,
        "dropped_damage_rows": dropped_damage_rows,
    }


def _sources_for_part_key(part_key: str, result_json: dict[str, Any]) -> list[str]:
    rows = (result_json.get("damage_table") or {}).get("rows") or []
    seen: set[str] = set()
    out: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        pn = str(row.get("part_name") or "")
        if _canonical_part_key(pn) != part_key:
            continue
        fn = str(row.get("source_filename") or "").strip()
        if fn and fn not in seen:
            seen.add(fn)
            out.append(fn)
    return out


def merge_docx_export_rows_by_part(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Дополнительное объединение уже собранных строк экспорта по одной детали
    (например, основной перечень + синтетические строки только по фотоматериалам).
    """
    if not rows:
        return []
    norm: list[dict[str, Any]] = []
    for r in rows:
        pn = normalize_expert_part_display(str(r.get("part_name") or ""))
        pk = _canonical_part_key(pn) or str(r.get("_part_key") or "")
        rr = dict(r)
        rr["part_name"] = pn[:200] if pn else str(r.get("part_name") or "")[:200]
        rr["_part_key"] = pk
        norm.append(rr)
    _hl = build_headlight_assembly_map([str(x.get("part_name") or "").strip() for x in norm if x.get("part_name")])
    for r in norm:
        pn0 = str(r.get("part_name") or "").strip()
        if pn0 and pn0 in _hl:
            r["part_name"] = _hl[pn0][:200]
            r["_part_key"] = _canonical_part_key(_hl[pn0]) or str(r.get("_part_key") or "")
    buckets: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    for r in norm:
        pk_only = str(r.get("_part_key") or "")
        if pk_only not in buckets:
            buckets[pk_only] = []
        buckets[pk_only].append(r)
    out: list[dict[str, Any]] = []
    for group in buckets.values():
        merged, _drops = _merge_export_rows_bucket(group, "docx_combined", len(out) + 1)
        out.append(merged)
    return out


def build_export_damage_rows(result_json: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Строки для таблицы «Вопрос 1» в DOCX: приоритет GPT → rule-based анализ → сырая таблица.
    Каждая строка: row_no заполняется позже; part_name, damage_description, expert_comment, source_filename (опц.).
    """
    branch, _n, rows, _drops = _build_export_damage_rows_internal(result_json)
    logger.info(
        "[damage_export] Таблица DOCX: источник строк = %s (%s шт.)",
        branch,
        len(rows),
    )
    return rows


def assign_row_numbers_export_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Проставляет row_no, убирает служебные ключи."""
    cleaned: list[dict[str, Any]] = []
    for i, r in enumerate(rows, start=1):
        item = {k: v for k, v in r.items() if not k.startswith("_")}
        item["row_no"] = i
        raw_m = r.get("_damage_description_raw")
        if raw_m is not None and str(raw_m).strip():
            item["damage_description_raw_for_match"] = str(raw_m).strip()
        cleaned.append(item)
    return cleaned
