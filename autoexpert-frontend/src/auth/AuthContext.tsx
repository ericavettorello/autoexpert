import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react"
import * as authApi from "../api/authApi"
import type { AuthUser } from "../api/authApi"

const TOKEN_KEY = "auth_token"
const USER_KEY = "auth_user"

export type AuthContextType = {
  token: string | null
  user: AuthUser | null
  isAuthenticated: boolean
  login: (email: string, password: string) => Promise<void>
  register: (email: string, fullName: string, password: string) => Promise<void>
  logout: () => void
}

const AuthContext = createContext<AuthContextType | null>(null)

function loadStored(): { token: string | null; user: AuthUser | null } {
  const token = localStorage.getItem(TOKEN_KEY)
  let user: AuthUser | null = null
  try {
    const userJson = localStorage.getItem(USER_KEY)
    if (userJson) user = JSON.parse(userJson) as AuthUser
  } catch {
    // повреждённые данные в localStorage — игнорируем
  }
  return { token, user }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(() => loadStored().token)
  const [user, setUser] = useState<AuthUser | null>(() => loadStored().user)

  useEffect(() => {
    const { token: t } = loadStored()
    setToken(t)
    if (t) {
      const u = localStorage.getItem(USER_KEY)
      setUser(u ? (JSON.parse(u) as AuthUser) : null)
    } else {
      setUser(null)
    }
  }, [])

  const login = useCallback(async (email: string, password: string) => {
    const res = await authApi.login(email, password)
    setToken(res.access_token)
    setUser(res.user)
    localStorage.setItem(TOKEN_KEY, res.access_token)
    localStorage.setItem(USER_KEY, JSON.stringify(res.user))
  }, [])

  const register = useCallback(
    async (email: string, fullName: string, password: string) => {
      await authApi.register(email, fullName, password)
      const res = await authApi.login(email, password)
      setToken(res.access_token)
      setUser(res.user)
      localStorage.setItem(TOKEN_KEY, res.access_token)
      localStorage.setItem(USER_KEY, JSON.stringify(res.user))
    },
    []
  )

  const logout = useCallback(() => {
    setToken(null)
    setUser(null)
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(USER_KEY)
  }, [])

  const value = useMemo<AuthContextType>(
    () => ({
      token,
      user,
      isAuthenticated: !!token,
      login,
      register,
      logout,
    }),
    [token, user, login, register, logout]
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthContextType {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error("useAuth must be used within AuthProvider")
  return ctx
}
