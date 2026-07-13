export interface Case {
  id: number
  case_number: string
  status: string
  progress: number
  result_summary?: string
  created_at: string
  result_docx_path?: string
  result_questions_docx_path?: string
}
