import axios, { type AxiosError, type AxiosResponse } from "axios"
import { Case } from "../types/case"
import { CaseDetails } from "../types/caseDetails"
import { API_BASE_URL } from "../config"
import { reportError } from "./logsApi"

const TOKEN_KEY = "auth_token"

const api = axios.create({
  baseURL: API_BASE_URL,
})

api.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_KEY)
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

api.interceptors.response.use(
  (res: AxiosResponse) => res,
  (err: AxiosError) => {
    const url = err.config?.url ?? err.request?.responseURL ?? "unknown"
    const status = err.response?.status
    reportError("API request failed", {
      url,
      status: status ?? "network_error",
      message: err.message,
    })
    return Promise.reject(err)
  }
)

export const getCases = async (): Promise<Case[]> => {
  const response = await api.get("/cases")
  return response.data
}

export const getCaseById = async (id: string): Promise<CaseDetails> => {
  const response = await api.get(`/cases/${id}`)
  return response.data
}

export const createCase = async (): Promise<CaseDetails> => {
  const response = await api.post<CaseDetails>("/cases", {})
  return response.data
}

/** Скачивание DOCX с заголовком Bearer (обычная ссылка <a href> токен не передаёт). */
export const downloadCaseDocx = async (id: number | string): Promise<void> => {
  const response = await api.get<Blob>(`/cases/${id}/export/docx`, {
    responseType: "blob",
  })
  const blob = response.data
  const ct = String(response.headers["content-type"] ?? "").toLowerCase()
  if (ct.includes("application/json") || blob.type === "application/json") {
    const raw = await blob.text()
    let msg = raw
    try {
      const j = JSON.parse(raw) as { detail?: string | string[] }
      if (typeof j.detail === "string") msg = j.detail
      else if (Array.isArray(j.detail)) msg = j.detail.map(String).join("; ")
    } catch {
      /* ignore */
    }
    throw new Error(msg || "Скачивание не удалось (ошибка API)")
  }
  const cd = response.headers["content-disposition"] as string | undefined
  let filename = `autoexpert_case_${id}.docx`
  if (cd) {
    const star = /filename\*=(?:UTF-8'')?([^;\n]+)/i.exec(cd)
    if (star?.[1]) {
      const raw = star[1].trim().replace(/^["']|["']$/g, "")
      try {
        filename = decodeURIComponent(raw)
      } catch {
        filename = raw
      }
    } else {
      const plain = /filename[^;=\n]*=((['"]).*?\2|[^;\n]*)/i.exec(cd)
      if (plain?.[1]) {
        filename = decodeURIComponent(plain[1].replace(/['"]/g, "").trim())
      }
    }
  }
  const url = window.URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.URL.revokeObjectURL(url)
}

/** DOCX только с ответами по вопросам 1 и 2 (отдельный файл). */
export const downloadCaseQuestionsDocx = async (id: number | string): Promise<void> => {
  const response = await api.get<Blob>(`/cases/${id}/export/questions-docx`, {
    responseType: "blob",
  })
  const blob = response.data
  const ct = String(response.headers["content-type"] ?? "").toLowerCase()
  if (ct.includes("application/json") || blob.type === "application/json") {
    const raw = await blob.text()
    let msg = raw
    try {
      const j = JSON.parse(raw) as { detail?: string | string[] }
      if (typeof j.detail === "string") msg = j.detail
      else if (Array.isArray(j.detail)) msg = j.detail.map(String).join("; ")
    } catch {
      /* ignore */
    }
    throw new Error(msg || "Скачивание не удалось (ошибка API)")
  }
  const cd = response.headers["content-disposition"] as string | undefined
  let filename = `expert_questions_${id}.docx`
  if (cd) {
    const star = /filename\*=(?:UTF-8'')?([^;\n]+)/i.exec(cd)
    if (star?.[1]) {
      const rawFn = star[1].trim().replace(/^["']|["']$/g, "")
      try {
        filename = decodeURIComponent(rawFn)
      } catch {
        filename = rawFn
      }
    } else {
      const plain = /filename[^;=\n]*=((['"]).*?\2|[^;\n]*)/i.exec(cd)
      if (plain?.[1]) {
        filename = decodeURIComponent(plain[1].replace(/['"]/g, "").trim())
      }
    }
  }
  const url = window.URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.URL.revokeObjectURL(url)
}
