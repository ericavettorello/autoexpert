import { useEffect, useState } from "react"
import { Link, useNavigate } from "react-router-dom"
import { Case } from "../types/case"
import { getCases, downloadCaseDocx, downloadCaseQuestionsDocx } from "../api/casesApi"
import { reportError } from "../api/logsApi"
import {
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Paper,
  Link as MuiLink,
  Chip,
  Typography,
  Button,
  Stack,
} from "@mui/material"

function statusColor(status: string): "success" | "info" | "warning" | "error" | "default" {
  const s = status.toUpperCase()
  if (s === "DONE") return "success"
  if (s === "PROCESSING") return "info"
  if (s === "FAILED") return "error"
  return "default"
}

export default function CasesTable() {
  const navigate = useNavigate()
  const [cases, setCases] = useState<Case[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setLoading(true)
    setError(null)
    getCases()
      .then(setCases)
      .catch((err) => {
        reportError("Не удалось загрузить архив дел", {
          source: "CasesTable",
          error: err instanceof Error ? err.message : String(err),
        })
        setError("Не удалось загрузить архив дел")
      })
      .finally(() => setLoading(false))
  }, [])

  const messageBelow =
    loading
      ? "Загрузка..."
      : error
        ? error
        : cases.length === 0
          ? "Архив пока пустой"
          : null

  return (
    <>
      <TableContainer component={Paper}>
        <Table>
          <TableHead>
            <TableRow>
              <TableCell>№</TableCell>
              <TableCell>Дело</TableCell>
              <TableCell>Статус</TableCell>
              <TableCell>Повреждения</TableCell>
              <TableCell>Дата</TableCell>
              <TableCell align="center">Открыть</TableCell>
              <TableCell>Отчёты DOCX</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {loading ? (
              <TableRow>
                <TableCell colSpan={7} align="center">
                  <Typography color="text.secondary">Загрузка...</Typography>
                </TableCell>
              </TableRow>
            ) : (
              cases.map((c: Case, index: number) => (
                <TableRow
                  key={c.id}
                  hover
                  sx={{ cursor: "pointer" }}
                  onClick={() => navigate(`/cases/${c.id}`)}
                >
                  <TableCell>{index + 1}</TableCell>
                  <TableCell>
                    <MuiLink
                      component={Link}
                      to={`/cases/${c.id}`}
                      underline="hover"
                      onClick={(e: React.MouseEvent) => e.stopPropagation()}
                    >
                      {c.case_number}
                    </MuiLink>
                  </TableCell>
                  <TableCell>
                    <Chip label={c.status} size="small" color={statusColor(c.status)} />
                  </TableCell>
                  <TableCell>{c.result_summary ?? "—"}</TableCell>
                  <TableCell>
                    {new Date(c.created_at).toLocaleDateString("ru-RU")}
                  </TableCell>
                  <TableCell align="center" onClick={(e: React.MouseEvent) => e.stopPropagation()}>
                    <Button component={Link} to={`/cases/${c.id}`} size="small" variant="outlined">
                      Открыть
                    </Button>
                  </TableCell>
                  <TableCell onClick={(e: React.MouseEvent) => e.stopPropagation()}>
                    <Stack direction="column" spacing={0.5} alignItems="flex-start">
                      {c.result_questions_docx_path ? (
                        <Button
                          size="small"
                          variant="text"
                          onClick={async (e) => {
                            e.stopPropagation()
                            try {
                              await downloadCaseQuestionsDocx(c.id)
                            } catch (err) {
                              const msg =
                                err instanceof Error
                                  ? err.message
                                  : "Не удалось скачать файл вопросов 1–2."
                              alert(msg)
                            }
                          }}
                        >
                          Вопросы 1–2
                        </Button>
                      ) : null}
                      {c.result_docx_path ? (
                        <Button
                          size="small"
                          variant="text"
                          onClick={async (e) => {
                            e.stopPropagation()
                            try {
                              await downloadCaseDocx(c.id)
                            } catch (err) {
                              const msg =
                                err instanceof Error
                                  ? err.message
                                  : "Не удалось скачать файл. Войдите в систему и откройте дело снова."
                              alert(msg)
                            }
                          }}
                        >
                          Полный отчёт
                        </Button>
                      ) : null}
                      {!c.result_questions_docx_path && !c.result_docx_path ? "—" : null}
                    </Stack>
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </TableContainer>
      {messageBelow !== null && (
        <Typography
          sx={{ mt: 2 }}
          color={error ? "error" : "text.secondary"}
          align="center"
        >
          {messageBelow}
        </Typography>
      )}
    </>
  )
}
