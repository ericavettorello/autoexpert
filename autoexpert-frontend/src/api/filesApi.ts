import axios, { type AxiosError } from "axios"
import { API_BASE_URL } from "../config"
import { reportError } from "./logsApi"
import type { Document } from "../types/document"

const TOKEN_KEY = "auth_token"

const api = axios.create({
  baseURL: API_BASE_URL,
})

api.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_KEY)
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

export async function getDocuments(caseId: string): Promise<Document[]> {
  const { data } = await api.get<Document[]>(`/cases/${caseId}/documents`)
  return data
}

export async function uploadFiles(caseId: string, files: File[]): Promise<Document[]> {
  const formData = new FormData()
  files.forEach((file) => formData.append("files", file))
  try {
    const { data } = await api.post<Document[]>(`/cases/${caseId}/files`, formData)
    return data
  } catch (err) {
    const axiosErr = err as AxiosError<{ detail?: string }>
    const detail = axiosErr.response?.data?.detail
    reportError("Upload files failed", {
      caseId,
      status: axiosErr.response?.status,
      detail: typeof detail === "string" ? detail : JSON.stringify(detail ?? ""),
    })
    throw err
  }
}
