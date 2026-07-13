import { useCallback, useEffect, useRef, useState } from "react"
import { useParams, useNavigate } from "react-router-dom"
import type { AxiosError } from "axios"
import { getCaseById, downloadCaseDocx, downloadCaseQuestionsDocx } from "../api/casesApi"
import { getCaseLogs, type CaseLog } from "../api/caseLogsApi"
import { getDocuments, uploadFiles } from "../api/filesApi"
import { startProcessing } from "../api/processApi"
import { getCaseResult } from "../api/resultsApi"
import { reportError } from "../api/logsApi"
import type { CaseDetails } from "../types/caseDetails"
import type { Document } from "../types/document"
import {
  Container,
  Paper,
  Typography,
  Button,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Stack,
  Chip,
  Box,
  Alert,
  LinearProgress,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  List,
  ListItem,
  Accordion,
  AccordionSummary,
  AccordionDetails,
} from "@mui/material"

export default function CaseDetailsPage() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const [caseData, setCaseData] = useState<CaseDetails | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [selectedFiles, setSelectedFiles] = useState<File[]>([])
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [documents, setDocuments] = useState<Document[]>([])
  const [documentsLoadError, setDocumentsLoadError] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const initialRefreshDone = useRef(false)
  const documentsLoadedForIdRef = useRef<string | null>(null)
  const [processing, setProcessing] = useState(false)
  const [processError, setProcessError] = useState<string | null>(null)
  const [caseLogs, setCaseLogs] = useState<CaseLog[]>([])
  const [logLevelFilter, setLogLevelFilter] = useState<string>("ALL")
  const [docxDownloadError, setDocxDownloadError] = useState<string | null>(null)

  const refreshLogs = useCallback(async () => {
    if (!id) return
    try {
      const logs = await getCaseLogs(id)
      setCaseLogs(logs)
    } catch {
      // не блокируем UI при ошибке загрузки логов
    }
  }, [id])

  const refreshDocuments = useCallback(async (): Promise<boolean> => {
    if (!id) return false
    try {
      const docs = await getDocuments(id)
      setDocuments(docs)
      setDocumentsLoadError(null)
      return true
    } catch {
      setDocumentsLoadError("Не удалось загрузить список документов")
      return false
    }
  }, [id])

  const refreshResult = useCallback(async () => {
    if (!id) return
    const result = await getCaseResult(id)
    setCaseData((prev) => {
      if (!prev) return prev
      return {
        ...prev,
        status: result.status,
        progress: result.progress,
        result_summary: result.result_summary ?? prev.result_summary,
        result_json: result.result_json ?? prev.result_json,
        error_message: result.error_message ?? null,
        result_docx_path: result.result_docx_path ?? prev.result_docx_path,
        result_questions_docx_path:
          result.result_questions_docx_path ?? prev.result_questions_docx_path,
      }
    })
    if (result.status === "DONE") {
      getCaseById(id).then(setCaseData)
    }
  }, [id])

  useEffect(() => {
    if (!id) return
    initialRefreshDone.current = false
    documentsLoadedForIdRef.current = null
    setLoading(true)
    setError(null)
    setDocuments([])
    setDocumentsLoadError(null)
    getCaseById(id)
      .then((data) => {
        setCaseData(data)
        return getDocuments(id)
          .then((docs) => {
            setDocuments(docs)
            setDocumentsLoadError(null)
          })
          .catch(() => {
            setDocuments([])
            setDocumentsLoadError("Не удалось загрузить список документов")
          })
      })
      .catch((err) => {
        reportError("Не удалось загрузить дело", {
          source: "CaseDetailsPage",
          caseId: id,
          error: err instanceof Error ? err.message : String(err),
        })
        setError("Не удалось загрузить дело")
      })
      .finally(() => setLoading(false))
  }, [id])

  useEffect(() => {
    if (!id || loading || !caseData) return
    if (documentsLoadedForIdRef.current === id) return
    let cancelled = false
    refreshDocuments().then((ok) => {
      if (ok && !cancelled) documentsLoadedForIdRef.current = id
    })
    return () => {
      cancelled = true
    }
  }, [id, loading, caseData, refreshDocuments])

  useEffect(() => {
    if (!id || loading || !caseData || initialRefreshDone.current) return
    initialRefreshDone.current = true
    refreshResult()
    refreshLogs()
  }, [id, loading, caseData, refreshResult, refreshLogs])

  useEffect(() => {
    if (!id) return
    if (caseData?.status !== "QUEUED" && caseData?.status !== "PROCESSING") return
    const interval = setInterval(() => {
      refreshResult()
      refreshLogs()
    }, 2500)
    return () => clearInterval(interval)
  }, [id, caseData?.status])

  const handleStartProcessing = async () => {
    if (!id) return
    setProcessError(null)
    setProcessing(true)
    try {
      await startProcessing(id)
      await refreshResult()
    } catch {
      setProcessError("Не удалось запустить анализ")
    } finally {
      setProcessing(false)
    }
  }

  const getStatusColor = (
    status: string
  ): "default" | "warning" | "info" | "success" | "error" => {
    const s = status.toUpperCase()
    if (s === "NEW") return "default"
    if (s === "QUEUED") return "warning"
    if (s === "PROCESSING") return "info"
    if (s === "DONE") return "success"
    if (s === "FAILED") return "error"
    return "default"
  }

  const canStartAnalysis =
    caseData?.status === "NEW" || caseData?.status === "FAILED"
  const rawDamageRows = caseData?.result_json?.damage_table?.rows ?? []
  const exportDamageTable = caseData?.result_json?.export_damage_table
  /** Как в DOCX: итог экспорта; иначе сырой damage_table (старые дела без поля). */
  const damageTableRows =
    exportDamageTable && exportDamageTable.length > 0
      ? exportDamageTable
      : rawDamageRows.map((r, idx) => ({
          row_no: r.row_no ?? idx + 1,
          part_name: r.part_name,
          damage_description: r.damage_description,
          expert_comment: r.expert_comment,
          source_filename: r.source_filename,
        }))
  const damageNoteText = (row: {
    source_note?: string
    source_filename?: string
    expert_comment?: string
  }) =>
    row.source_note ??
    (row.source_filename
      ? row.source_filename.replace(/^.*[/\\]/, "")
      : undefined) ??
    row.expert_comment ??
    "—"
  const teDocs = caseData?.result_json?.text_extraction?.documents ?? []
  const hasOcrPopplerWarning = teDocs.some((d) =>
    (d.warnings ?? []).some((w) => {
      const s = String(w).toLowerCase()
      return (
        s.includes("poppler") ||
        s.includes("pdftoppm") ||
        s.includes("ocr") ||
        s.includes("tesseract") ||
        s.includes("page count") ||
        s.includes("распозна") ||
        s.includes("не была распознана")
      )
    })
  )
  const showDoneNoDamagesAlert =
    String(caseData?.status ?? "").toUpperCase() === "DONE" &&
    damageTableRows.length === 0

  const damageExportSummary = caseData?.result_json?.damage_export_summary
  const q2Final = caseData?.result_json?.question_2_final
  const reanalysisDiff = caseData?.result_json?.reanalysis_diff

  const Q2_AI_NOTICE_DEFAULT =
    "AI-анализ не был успешно завершён. Использован резервный автоматический вывод. Рекомендуется повторить анализ."

  const q2ShowAiAlert =
    !!q2Final &&
    (q2Final.fallback_used === true ||
      (!!q2Final.ai_status && q2Final.ai_status !== "ok"))

  const q2AlertMessage =
    typeof q2Final?.expert_notice === "string" && q2Final.expert_notice.trim().length > 0
      ? q2Final.expert_notice.trim()
      : Q2_AI_NOTICE_DEFAULT

  const q2AlertSeverity: "warning" | "error" | undefined = (() => {
    if (!q2Final || !q2ShowAiAlert) return undefined
    if (q2Final.ai_status === "error") return "error"
    if (q2Final.ai_status === "skipped") return "warning"
    if (q2Final.fallback_used === true) return "warning"
    return "warning"
  })()

  const q2ShortTrimmed =
    typeof q2Final?.short_answer === "string" ? q2Final.short_answer.trim() : ""
  const q2FinalTrimmed =
    typeof q2Final?.final_answer === "string" ? q2Final.final_answer.trim() : ""

  const q2ShowAnswerPaper =
    !!q2Final &&
    (q2ShortTrimmed.length > 0 || q2FinalTrimmed.length > 0 || !!q2Final.error)

  const filteredLogs =
    logLevelFilter === "ALL"
      ? caseLogs
      : caseLogs.filter((l) => l.level.toUpperCase() === logLevelFilter)

  const formatLogTime = (ts: string) => {
    const t = ts.includes("T") ? ts.split("T")[1] : ts
    return t ? t.slice(0, 8) : ts
  }

  const getLogLevelColor = (level: string): "default" | "info" | "warning" | "error" => {
    const s = level.toUpperCase()
    if (s === "ERROR") return "error"
    if (s === "WARNING" || s === "WARN") return "warning"
    if (s === "INFO") return "info"
    return "default"
  }

  const getDocumentStatusColor = (
    status: string
  ): "default" | "info" | "warning" | "success" | "error" => {
    const s = (status ?? "").toLowerCase()
    if (s === "uploaded") return "default"
    if (s === "processing") return "info"
    if (s === "processed") return "success"
    if (s === "error") return "error"
    if (s === "queued") return "warning"
    return "default"
  }

  const getDocumentStatusLabel = (status: string): string => {
    const s = (status ?? "").toLowerCase()
    if (s === "uploaded") return "Загружен"
    if (s === "processing") return "Обрабатывается"
    if (s === "processed") return "Обработан"
    if (s === "error") return "Ошибка"
    if (s === "queued") return "В очереди"
    return status
  }

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (!e.target.files) return
    setSelectedFiles(Array.from(e.target.files))
  }

  const handleUpload = async () => {
    if (!id || selectedFiles.length === 0) return
    setUploading(true)
    setUploadError(null)
    try {
      const uploaded = await uploadFiles(id, selectedFiles)
      setDocuments((prev) => [...prev, ...uploaded])
      await refreshDocuments()
      setSelectedFiles([])
      if (fileInputRef.current) fileInputRef.current.value = ""
    } catch (err) {
      const msg = (err as AxiosError<{ detail?: string | string[] }>).response?.data?.detail
      setUploadError(
        typeof msg === "string"
          ? msg
          : Array.isArray(msg)
            ? msg.join(" ")
            : "Ошибка загрузки файлов"
      )
    } finally {
      setUploading(false)
    }
  }

  if (loading) {
    return (
      <Container maxWidth="lg" sx={{ py: 4 }}>
        <Typography>Загрузка дела...</Typography>
      </Container>
    )
  }

  if (error || !caseData) {
    return (
      <Container maxWidth="lg" sx={{ py: 4 }}>
        <Alert severity="error" sx={{ mb: 2 }}>
          {error ?? "Дело не найдено"}
        </Alert>
        <Button variant="outlined" onClick={() => navigate("/cases")}>
          ← Назад к архиву
        </Button>
      </Container>
    )
  }

  return (
    <Container maxWidth="lg" sx={{ py: 4 }}>
      <Stack spacing={3}>
        <Box display="flex" alignItems="center" gap={2} flexWrap="wrap">
          <Button
            variant="outlined"
            size="small"
            onClick={() => navigate("/cases")}
          >
            ← Назад к архиву
          </Button>
        </Box>

        <Paper sx={{ p: 3 }}>
          <Typography variant="h5" gutterBottom>
            Дело № {caseData.case_number}
          </Typography>
          <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap" sx={{ mt: 1 }}>
            <Chip label={caseData.status} size="small" color={getStatusColor(caseData.status)} />
            <Typography variant="body2" color="text.secondary">
              Прогресс: {caseData.progress}%
            </Typography>
            {caseData.result_summary && (
              <Typography variant="body2">{caseData.result_summary}</Typography>
            )}
            <Typography variant="body2" color="text.secondary">
              Создано: {new Date(caseData.created_at).toLocaleString("ru-RU")}
            </Typography>
          </Stack>
          {damageExportSummary && (
            <Typography variant="body2" color="text.secondary" sx={{ mt: 1, maxWidth: 720 }}>
              Вопрос 1 (как в DOCX): извлечено исходных строк —{" "}
              {damageExportSummary.extracted_raw_count}, в итоговой таблице —{" "}
              {damageExportSummary.exported_table_count}; источник —{" "}
              {damageExportSummary.export_source_label_ru}
              {damageExportSummary.count_mismatch_note
                ? `. ${damageExportSummary.count_mismatch_note}`
                : ""}
            </Typography>
          )}
          {caseData.error_message && (
            <Alert severity="error" sx={{ mt: 2 }}>
              {caseData.error_message}
            </Alert>
          )}
          {(caseData.result_questions_docx_path || caseData.result_docx_path) && (
            <Box sx={{ mt: 2 }}>
              <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
                {caseData.result_questions_docx_path && (
                  <Button
                    variant="contained"
                    color="primary"
                    onClick={async () => {
                      setDocxDownloadError(null)
                      try {
                        await downloadCaseQuestionsDocx(caseData.id)
                      } catch (e) {
                        const msg =
                          e instanceof Error
                            ? e.message
                            : "Не удалось скачать файл ответов по вопросам 1–2."
                        setDocxDownloadError(msg)
                      }
                    }}
                  >
                    Скачать ответы по вопросам 1–2 (DOCX)
                  </Button>
                )}
                {caseData.result_docx_path && (
                  <Button
                    variant="outlined"
                    onClick={async () => {
                      setDocxDownloadError(null)
                      try {
                        await downloadCaseDocx(caseData.id)
                      } catch (e) {
                        const msg =
                          e instanceof Error
                            ? e.message
                            : "Не удалось скачать файл. Проверьте вход в систему и готовность заключения."
                        setDocxDownloadError(msg)
                      }
                    }}
                  >
                    Полный отчёт DOCX
                  </Button>
                )}
              </Stack>
              {docxDownloadError && (
                <Alert severity="error" sx={{ mt: 1 }} onClose={() => setDocxDownloadError(null)}>
                  {docxDownloadError}
                </Alert>
              )}
            </Box>
          )}
        </Paper>

        <Paper sx={{ p: 3 }}>
          <Typography variant="h6" gutterBottom>
            Обработка дела
          </Typography>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <Stack direction="row" alignItems="center" spacing={2} flexWrap="wrap">
              <Typography variant="body2" color="text.secondary">
                Статус:
              </Typography>
              <Chip label={caseData.status} size="small" color={getStatusColor(caseData.status)} />
              <Typography variant="body2" color="text.secondary">
                Прогресс: {caseData.progress}%
              </Typography>
            </Stack>
            <Box>
              <LinearProgress
                variant="determinate"
                value={Math.min(100, Math.max(0, caseData.progress))}
                sx={{ height: 8, borderRadius: 1 }}
              />
            </Box>
            {caseData.status === "FAILED" && (
              <Alert severity="error">
                Обработка завершилась с ошибкой
              </Alert>
            )}
            {processError && (
              <Alert severity="error" onClose={() => setProcessError(null)}>
                {processError}
              </Alert>
            )}
            <Button
              variant="contained"
              color="primary"
              onClick={handleStartProcessing}
              disabled={processing || !canStartAnalysis}
            >
              {processing
                ? "Запуск…"
                : caseData.status === "FAILED"
                  ? "Повторить анализ"
                  : "Начать анализ"}
            </Button>
          </Stack>
        </Paper>

        {q2ShowAiAlert && q2AlertSeverity && (
          <Alert severity={q2AlertSeverity}>
            {q2AlertMessage}
          </Alert>
        )}

        {q2ShowAnswerPaper && q2Final && (
          <Paper sx={{ p: 3 }}>
            <Typography variant="h6" gutterBottom>
              Ответ по Question 2
            </Typography>
            <Stack spacing={2}>
              {q2ShortTrimmed.length > 0 && (
                <Box>
                  <Typography variant="subtitle2" color="text.secondary" gutterBottom>
                    Кратко
                  </Typography>
                  <Typography variant="body2">{q2ShortTrimmed}</Typography>
                </Box>
              )}
              {q2FinalTrimmed.length > 0 && (
                <Box>
                  <Typography variant="subtitle2" color="text.secondary" gutterBottom>
                    Развёрнутый вывод
                  </Typography>
                  <Typography variant="body2" sx={{ whiteSpace: "pre-wrap" }}>
                    {q2FinalTrimmed}
                  </Typography>
                </Box>
              )}
              {q2Final.summary && (
                <Typography variant="caption" color="text.secondary" display="block">
                  Сводка: относимых — {q2Final.summary.related_count ?? 0}, неотносимых —{" "}
                  {q2Final.summary.not_related_count ?? 0}, неопределённых —{" "}
                  {q2Final.summary.undetermined_count ?? 0}
                </Typography>
              )}
              {q2Final.error && (
                <Alert severity="info">
                  <Typography variant="caption" component="div" sx={{ fontWeight: 600 }}>
                    Техническая ошибка (только для эксперта)
                  </Typography>
                  <Typography variant="body2" sx={{ mt: 0.5, fontFamily: "monospace" }}>
                    {q2Final.error}
                  </Typography>
                </Alert>
              )}
            </Stack>
          </Paper>
        )}

        <Paper sx={{ p: 3 }}>
          <Typography variant="h6" gutterBottom>
            Документы
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            Можно выбрать несколько файлов за раз (PDF, изображения и др.).
          </Typography>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <Box>
              <input
                ref={fileInputRef}
                accept="*/*"
                multiple
                type="file"
                id="case-files-input"
                onChange={handleFileChange}
                style={{ display: "none" }}
              />
              <Button
                variant="outlined"
                component="label"
                htmlFor="case-files-input"
                sx={{ mr: 2 }}
              >
                Выбрать файлы
              </Button>
              {selectedFiles.length > 0 && (
                <Typography component="span" variant="body2" color="text.secondary">
                  Выбрано файлов: {selectedFiles.length}
                  {selectedFiles.length <= 5
                    ? ` (${selectedFiles.map((f) => f.name).join(", ")})`
                    : ` (${selectedFiles.slice(0, 3).map((f) => f.name).join(", ")} и ещё ${selectedFiles.length - 3}…)`}
                </Typography>
              )}
            </Box>
            <Button
              variant="contained"
              onClick={handleUpload}
              disabled={
                uploading ||
                selectedFiles.length === 0 ||
                caseData.status === "PROCESSING" ||
                caseData.status === "QUEUED"
              }
            >
              {uploading ? "Загрузка…" : "Загрузить документы"}
            </Button>
            {uploadError && (
              <Alert severity="error" onClose={() => setUploadError(null)}>
                {uploadError}
              </Alert>
            )}
            <Box>
              <Typography variant="subtitle2" color="text.secondary" sx={{ mb: 1 }}>
                Загруженные файлы
              </Typography>
              {documentsLoadError && documents.length === 0 && (
                <Alert severity="warning" sx={{ mb: 1 }} onClose={() => setDocumentsLoadError(null)}>
                  {documentsLoadError}
                </Alert>
              )}
              {documents.length === 0 ? (
                <Typography variant="body2" color="text.secondary">
                  {documentsLoadError ? "Список документов недоступен" : "Нет загруженных файлов"}
                </Typography>
              ) : (
                <Stack component="ul" sx={{ listStyle: "none", pl: 0, m: 0 }} spacing={1}>
                  {documents.map((doc) => (
                    <Box
                      key={doc.id}
                      component="li"
                      sx={{
                        display: "flex",
                        alignItems: "flex-start",
                        justifyContent: "space-between",
                        gap: 2,
                      }}
                    >
                      <Box sx={{ minWidth: 0, flex: 1 }}>
                        <Typography variant="body2">{doc.filename}</Typography>
                        {doc.file_type && (
                          <Typography variant="caption" color="text.secondary" display="block">
                            {doc.file_type}
                          </Typography>
                        )}
                        {(doc as Document & { error_message?: string }).error_message && (
                          <Typography
                            variant="caption"
                            color="error"
                            display="block"
                            sx={{ mt: 0.25 }}
                          >
                            {(doc as Document & { error_message?: string }).error_message}
                          </Typography>
                        )}
                      </Box>
                      <Chip
                        label={getDocumentStatusLabel(doc.status)}
                        size="small"
                        color={getDocumentStatusColor(doc.status)}
                        sx={{ flexShrink: 0 }}
                      />
                    </Box>
                  ))}
                </Stack>
              )}
            </Box>
          </Stack>
        </Paper>

        <Paper sx={{ p: 3 }}>
          <Typography variant="h6" gutterBottom>
            Логи обработки
          </Typography>
          <FormControl size="small" sx={{ minWidth: 120, mb: 2 }}>
            <InputLabel>Уровень</InputLabel>
            <Select
              value={logLevelFilter}
              label="Уровень"
              onChange={(e) => setLogLevelFilter(e.target.value)}
            >
              <MenuItem value="ALL">Все</MenuItem>
              <MenuItem value="INFO">INFO</MenuItem>
              <MenuItem value="WARNING">WARNING</MenuItem>
              <MenuItem value="ERROR">ERROR</MenuItem>
            </Select>
          </FormControl>
          {filteredLogs.length === 0 ? (
            <Typography color="text.secondary">Логи пока отсутствуют</Typography>
          ) : (
            <List dense disablePadding sx={{ maxHeight: 320, overflow: "auto" }}>
              {filteredLogs.map((log, idx) => (
                <ListItem key={`${log.timestamp}-${idx}`} disableGutters sx={{ py: 0.25 }}>
                  <Stack direction="row" alignItems="center" spacing={1} flexWrap="wrap">
                    <Typography variant="caption" color="text.secondary" sx={{ fontFamily: "monospace" }}>
                      [{formatLogTime(log.timestamp)}]
                    </Typography>
                    <Chip
                      label={log.level}
                      size="small"
                      color={getLogLevelColor(log.level)}
                      sx={{ height: 20 }}
                    />
                    <Typography variant="body2" component="span">
                      {log.message}
                    </Typography>
                  </Stack>
                </ListItem>
              ))}
            </List>
          )}
        </Paper>

        <Paper sx={{ overflow: "hidden" }}>
          <Typography variant="h6" sx={{ px: 2, pt: 2 }}>
            Таблица повреждений
          </Typography>
          {hasOcrPopplerWarning && (
            <Alert severity="warning" sx={{ mx: 2, mt: 1 }}>
              Часть PDF не была распознана. Проверьте настройку OCR (Poppler/Tesseract).
            </Alert>
          )}
          {showDoneNoDamagesAlert && (
            <Alert severity="warning" sx={{ mx: 2, mt: 1 }}>
              Повреждения не были автоматически извлечены. Проверьте OCR/тип документов и попробуйте
              повторить анализ.
            </Alert>
          )}
          {damageTableRows.length === 0 ? (
            <Typography sx={{ p: 2 }} color="text.secondary">
              Повреждения пока отсутствуют
            </Typography>
          ) : (
            <TableContainer>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>№</TableCell>
                    <TableCell>Наименование</TableCell>
                    <TableCell>Описание повреждений</TableCell>
                    <TableCell>Примечание (источник)</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {damageTableRows.map((row) => (
                    <TableRow key={`${row.row_no}-${row.part_name}`}>
                      <TableCell>{row.row_no}</TableCell>
                      <TableCell>{row.part_name}</TableCell>
                      <TableCell>{row.damage_description ?? "—"}</TableCell>
                      <TableCell>{damageNoteText(row)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </Paper>

        {reanalysisDiff?.is_repeat_analysis && (
          <Accordion defaultExpanded={false} disableGutters>
            <AccordionSummary
              aria-controls="reanalysis-diff-content"
              id="reanalysis-diff-header"
              sx={{ px: 2, bgcolor: "action.hover" }}
            >
              <Typography variant="subtitle1" fontWeight={600}>
                Повторный анализ того же комплекта — изменения таблицы (только для эксперта, не в DOCX)
              </Typography>
            </AccordionSummary>
            <AccordionDetails sx={{ px: 0, pt: 0 }}>
              <Paper variant="outlined" sx={{ p: 2, border: "none" }}>
                <Typography variant="body2" sx={{ mb: 2 }}>
                  {reanalysisDiff.ui_intro_text ??
                    "При повторном анализе того же комплекта документов итоговая таблица изменилась. Ниже приведены строки, которые были исключены или объединены, и причины изменений."}
                </Typography>
                <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1 }}>
                  Было строк: {reanalysisDiff.previous_rows_count ?? "—"}, стало:{" "}
                  {reanalysisDiff.current_rows_count ?? "—"}
                  {reanalysisDiff.document_set_match_mode
                    ? ` · совпадение комплекта: ${reanalysisDiff.document_set_match_mode}`
                    : ""}
                </Typography>
                {(reanalysisDiff.notes?.length ?? 0) > 0 && (
                  <Stack spacing={0.5} sx={{ mb: 2 }}>
                    {reanalysisDiff.notes!.map((n, i) => (
                      <Alert key={i} severity="info" sx={{ py: 0 }}>
                        <Typography variant="body2">{n}</Typography>
                      </Alert>
                    ))}
                  </Stack>
                )}
                {(reanalysisDiff.removed_rows?.length ?? 0) > 0 && (
                  <Box sx={{ mb: 2 }}>
                    <Typography variant="subtitle2" gutterBottom>
                      Исключённые строки (итог)
                    </Typography>
                    <TableContainer>
                      <Table size="small">
                        <TableHead>
                          <TableRow>
                            <TableCell>Деталь</TableCell>
                            <TableCell>Описание</TableCell>
                            <TableCell>Код причины</TableCell>
                            <TableCell>Пояснение</TableCell>
                          </TableRow>
                        </TableHead>
                        <TableBody>
                          {reanalysisDiff.removed_rows!.map((r, idx) => (
                            <TableRow key={`rm-${idx}-${r.part_name}`}>
                              <TableCell>{r.part_name}</TableCell>
                              <TableCell>{r.damage_description}</TableCell>
                              <TableCell sx={{ fontFamily: "monospace", fontSize: "0.8rem" }}>
                                {r.reason_code}
                              </TableCell>
                              <TableCell>{r.reason_text}</TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </TableContainer>
                  </Box>
                )}
                {(reanalysisDiff.merged_rows?.length ?? 0) > 0 && (
                  <Box sx={{ mb: 2 }}>
                    <Typography variant="subtitle2" gutterBottom>
                      Слияния на этапе question_1_analysis (сырые дубли)
                    </Typography>
                    <List dense>
                      {reanalysisDiff.merged_rows!.map((m, idx) => (
                        <ListItem key={`mg-${idx}`} alignItems="flex-start" sx={{ flexDirection: "column" }}>
                          <Typography variant="body2">
                            → Строка №{m.into_row_no}: {m.into_part_name} — {m.into_damage_description}
                          </Typography>
                          <Typography variant="caption" color="text.secondary">
                            Из: {m.from_rows.map((f) => `${f.part_name}: ${f.damage_description}`).join(" · ")}
                          </Typography>
                          <Typography variant="caption" display="block" sx={{ mt: 0.5 }}>
                            {m.reason_text}
                          </Typography>
                        </ListItem>
                      ))}
                    </List>
                  </Box>
                )}
                {reanalysisDiff.reason_code_counts &&
                  Object.keys(reanalysisDiff.reason_code_counts).length > 0 && (
                    <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
                      Сводка кодов:{" "}
                      {Object.entries(reanalysisDiff.reason_code_counts)
                        .map(([k, v]) => `${k}=${v}`)
                        .join(", ")}
                    </Typography>
                  )}
              </Paper>
            </AccordionDetails>
          </Accordion>
        )}
      </Stack>
    </Container>
  )
}
