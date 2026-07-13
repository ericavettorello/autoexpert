import axios from "axios"
import { API_BASE_URL } from "../config"

export type AuthUser = {
  id: number
  email: string
  full_name?: string
  is_active: boolean
  created_at: string
}

export type LoginResponse = {
  access_token: string
  token_type: string
  user: AuthUser
}

const authApi = axios.create({
  baseURL: API_BASE_URL,
  headers: { "Content-Type": "application/json" },
})

export async function login(email: string, password: string): Promise<LoginResponse> {
  const { data } = await authApi.post<LoginResponse>("/auth/login", { email, password })
  return data
}

export async function register(
  email: string,
  full_name: string,
  password: string
): Promise<AuthUser> {
  const { data } = await authApi.post<AuthUser>("/auth/register", {
    email,
    full_name,
    password,
  })
  return data
}

export async function getMe(token: string): Promise<AuthUser> {
  const { data } = await authApi.get<AuthUser>("/auth/me", {
    headers: { Authorization: `Bearer ${token}` },
  })
  return data
}
