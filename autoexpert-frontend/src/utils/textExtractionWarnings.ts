/** Информационные предупреждения при успешном или штатном OCR — не ошибка. */
const OCR_INFO_PATTERNS = [
  "text extracted via ocr",
  "pdf does not contain extractable text, ocr may be required",
] as const

/** Реальные сбои OCR / Poppler / Tesseract (см. app/services/parsing/extract_text.py). */
const OCR_FAILURE_PATTERNS = [
  "ocr skipped",
  "ocr failed",
  "ocr conversion error",
  "ocr extraction error",
  "ocr did not return readable text",
  "poppler is not available",
  "poppler is missing",
  "pdftoppm not found",
  "tesseract not found",
  "configure poppler_path",
  "page count",
] as const

export function isOcrPopplerFailureWarning(raw: unknown): boolean {
  const s = String(raw ?? "")
    .toLowerCase()
    .trim()
  if (!s) return false
  if (OCR_INFO_PATTERNS.some((p) => s.includes(p))) return false
  return OCR_FAILURE_PATTERNS.some((p) => s.includes(p))
}

export function hasTextExtractionOcrFailure(
  documents: Array<{ warnings?: unknown[] }> | undefined | null
): boolean {
  if (!documents?.length) return false
  return documents.some((d) =>
    (d.warnings ?? []).some((w) => isOcrPopplerFailureWarning(w))
  )
}
