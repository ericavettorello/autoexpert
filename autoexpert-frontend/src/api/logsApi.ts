import axios from "axios"
import { API_BASE_URL } from "../config"

const api = axios.create({
  baseURL: API_BASE_URL,
})

export interface FrontendLogPayload {
  message: string
  level?: "ERROR" | "WARN" | "INFO"
  context?: Record<string, unknown>
}

/**
 * Отправить ошибку/предупреждение на backend для записи в autoexpert.log.
 * Вызов не блокирует UI (fire-and-forget).
 */
export function reportError(
  message: string,
  context?: Record<string, unknown>,
  level: FrontendLogPayload["level"] = "ERROR"
): void {
  api
    .post("/logs", { message, level, context })
    .catch(() => {
      // Игнорируем ошибку отправки лога, чтобы не засорять консоль
    })
  // без await — не ждём ответа
}
