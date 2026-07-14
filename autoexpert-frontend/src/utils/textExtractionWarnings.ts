/** Информационные предупреждения при успешном или штатном OCR — не ошибка. */
const OCR_INFO_PATTERNS = [
  "text extracted via ocr",
  "pdf does not contain extractable text, ocr may be required",
] as const

/** Явные сообщения о сбое OCR / Poppler / Tesseract (extract_text.py). */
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
  "не была распознана",
  "не распознан",
  "не распознано",
  "ошибка ocr",
  "сбой ocr",
] as const

/**
 * Общие ключевые слова (как в исходном CaseDetailsPage), но только после
 * исключения информационных сообщений об успешном OCR.
 */
const OCR_KEYWORD_HINTS = [
  "poppler",
  "pdftoppm",
  "tesseract",
  "page count",
  "ocr",
  "распозна",
] as const

type TextExtractionDoc = {
  file_type?: unknown
  is_text_extracted?: boolean
  warnings?: unknown[]
}

export function isOcrPopplerFailureWarning(raw: unknown): boolean {
  const s = String(raw ?? "")
    .toLowerCase()
    .trim()
  if (!s) return false
  if (OCR_INFO_PATTERNS.some((p) => s.includes(p))) return false
  if (OCR_FAILURE_PATTERNS.some((p) => s.includes(p))) return true
  return OCR_KEYWORD_HINTS.some((p) => s.includes(p))
}

/** PDF: OCR запускался, но текст так и не извлечён (нет success-warning). */
export function isPdfWithFailedOcrAttempt(doc: TextExtractionDoc): boolean {
  const fileType = String(doc.file_type ?? "")
    .toLowerCase()
    .trim()
  if (fileType !== "pdf") return false
  if (doc.is_text_extracted === true) return false

  const warnings = (doc.warnings ?? []).map((w) => String(w).toLowerCase())
  if (!warnings.length) return false

  const ocrPathEntered = warnings.some((w) =>
    OCR_INFO_PATTERNS.some((p) => w.includes(p))
  )
  const ocrSucceeded = warnings.some((w) => w.includes("text extracted via ocr"))

  return ocrPathEntered && !ocrSucceeded
}

export function hasTextExtractionOcrFailure(
  documents: TextExtractionDoc[] | undefined | null
): boolean {
  if (!documents?.length) return false
  return documents.some(
    (d) =>
      (d.warnings ?? []).some((w) => isOcrPopplerFailureWarning(w)) ||
      isPdfWithFailedOcrAttempt(d)
  )
}
