"""Разбор JSON из ответа GPT (markdown fences, обрезка)."""

from __future__ import annotations

import json
import re
from typing import Any


def extract_json_object_from_response(raw: str) -> dict[str, Any] | None:
    s = (raw or "").strip()
    if not s:
        return None

    fence = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```\s*$", s, re.IGNORECASE)
    if fence:
        s = fence.group(1).strip()

    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    start = s.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(s)):
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
            if depth == 0:
                chunk = s[start : i + 1]
                try:
                    obj = json.loads(chunk)
                    return obj if isinstance(obj, dict) else None
                except json.JSONDecodeError:
                    return None
    return None
