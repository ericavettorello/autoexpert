import axios from "axios"
import { API_BASE_URL } from "../config"

const TOKEN_KEY = "auth_token"

const api = axios.create({
  baseURL: API_BASE_URL,
})

api.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_KEY)
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

export type CaseResult = {
  case_id: number
  status: string
  progress: number
  result_summary?: string | null
  result_json?: unknown
  error_message?: string | null
  result_docx_path?: string | null
  result_questions_docx_path?: string | null
}

export async function getCaseResult(caseId: string): Promise<CaseResult> {
  const { data } = await api.get<CaseResult>(`/cases/${caseId}/result`)
  return data
}
