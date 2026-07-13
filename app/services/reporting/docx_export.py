"""
Экспорт результата в docx (итоговый отчёт по делу).
Пока заглушка — позже: python-docx, шаблоны, подстановка result_json.
"""
from pathlib import Path
from typing import Any


def build_case_docx(
    case_id: int,
    result_json: dict[str, Any],
    result_summary: str | None,
    output_dir: Path | str,
) -> Path:
    """
    Собрать итоговый docx по делу и сохранить в output_dir.
    Возвращает путь к созданному файлу.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"case_{case_id}_report.docx"
    # TODO: создать документ через python-docx, заполнить из result_json/summary
    out_path.touch()
    return out_path
