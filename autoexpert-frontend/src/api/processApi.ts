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

export type StartProcessingResponse = {
  status: string
  case_id: number
  task_id: string
}

export async function startProcessing(caseId: string): Promise<StartProcessingResponse> {
  const { data } = await api.post<StartProcessingResponse>(`/cases/${caseId}/process`)
  return data
}
