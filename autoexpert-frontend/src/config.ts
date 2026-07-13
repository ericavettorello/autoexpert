/**
 * Базовый URL API. В Docker (nginx proxy) задаётся через VITE_API_BASE_URL=/api/v1.
 * Локальная разработка: без переменной — http://localhost:8000/api/v1.
 */
export const API_BASE_URL =
  (import.meta.env.VITE_API_BASE_URL as string | undefined) ||
  "http://localhost:8000/api/v1"
