import { useState } from "react"
import { useNavigate } from "react-router-dom"
import { Alert, Box, Button, Stack, Typography } from "@mui/material"
import { useAuth } from "../auth/AuthContext"
import { createCase } from "../api/casesApi"
import CasesTable from "../components/CasesTable"

export default function CasesPage() {
  const { logout } = useAuth()
  const navigate = useNavigate()
  const [createLoading, setCreateLoading] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)

  const handleLogout = () => {
    logout()
    navigate("/login", { replace: true })
  }

  const handleCreateCase = async () => {
    setCreateError(null)
    setCreateLoading(true)
    try {
      const created = await createCase()
      navigate(`/cases/${created.id}`)
    } catch {
      setCreateError("Не удалось создать дело")
    } finally {
      setCreateLoading(false)
    }
  }

  return (
    <Box sx={{ padding: 3 }}>
      <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 2 }}>
        <Typography variant="h5" component="h1">
          Архив экспертиз
        </Typography>
        <Stack direction="row" spacing={1}>
          <Button
            variant="contained"
            color="primary"
            onClick={handleCreateCase}
            disabled={createLoading}
          >
            {createLoading ? "Создание…" : "+ Создать новое дело"}
          </Button>
          <Button variant="outlined" color="primary" onClick={handleLogout}>
            Выйти
          </Button>
        </Stack>
      </Stack>
      {createError && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setCreateError(null)}>
          {createError}
        </Alert>
      )}
      <CasesTable />
    </Box>
  )
}
