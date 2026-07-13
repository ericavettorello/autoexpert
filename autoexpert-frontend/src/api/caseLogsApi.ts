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

export interface CaseLog {
  timestamp: string
  level: string
  message: string
}

export async function getCaseLogs(caseId: string): Promise<CaseLog[]> {
  const { data } = await api.get<CaseLog[]>(`/cases/${caseId}/logs`)
  return data
}
