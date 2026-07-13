export interface DamageRow {
  row_no: number
  part_name: string
  damage_description: string
  expert_comment?: string
  source_filename?: string
}

/** Строки итоговой таблицы как в DOCX (вопрос 1): совпадают с build_export_damage_rows. */
export interface ExportDamageTableRow {
  row_no: number
  part_name?: string
  damage_description?: string
  expert_comment?: string
  /** Источники для колонки «Примечание» (имена файлов; то же, что в DOCX). */
  source_note?: string
}

/** Вывод по Вопросу 2 (из пайплайна; для панели эксперта) */
/** Сравнение с прошлым прогоном при том же комплекте файлов (только UI эксперта, не в DOCX). */
export interface ReanalysisDiffRow {
  part_name: string
  damage_description: string
  reason_code: string
  reason_text: string
}

export interface ReanalysisDiffMergedRow {
  into_row_no: number
  into_part_name: string
  into_damage_description: string
  from_rows: Array<{ part_name: string; damage_description: string }>
  reason_code: string
  reason_text: string
}

export interface ReanalysisDiff {
  is_repeat_analysis?: boolean
  same_document_set?: boolean
  document_set_match_mode?: string
  previous_rows_count?: number
  current_rows_count?: number
  previous_export_branch?: string | null
  current_export_branch?: string | null
  ui_intro_text?: string
  removed_rows?: ReanalysisDiffRow[]
  merged_rows?: ReanalysisDiffMergedRow[]
  duplicate_rows?: ReanalysisDiffRow[]
  filtered_rows?: ReanalysisDiffRow[]
  invalid_rows?: ReanalysisDiffRow[]
  notes?: string[]
  reason_code_counts?: Record<string, number>
}

export interface Question2Final {
  final_answer?: string
  short_answer?: string
  summary?: {
    related_count?: number
    not_related_count?: number
    undetermined_count?: number
  }
  ai_status?: "ok" | "error" | "skipped" | "not_used"
  fallback_used?: boolean
  expert_notice?: string | null
  error?: string
  raw_preview?: string
  skipped?: boolean
}

/** Сводка по экспорту таблицы повреждений (вопрос 1), согласована с DOCX. */
export interface DamageExportSummary {
  extracted_raw_count: number
  exported_table_count: number
  /** question_1_gpt | question_1_analysis | damage_table */
  export_source: string
  export_source_label_ru: string
  /** Развёрнутое пояснение только для ветки GPT, если итоговых строк меньше сырых. */
  count_mismatch_note?: string | null
}

/** Сопоставление строки экспорта с файлами фото (после text↔photo matching). */
export interface PhotoMatchEntry {
  damage_id?: string | number | null
  matched_images?: string[]
  confidence?: number
}

/** Дополнительные повреждения только по фото (не в тексте дела). */
export interface AdditionalPhotoDamageEntry {
  part?: string
  description?: string
  images?: string[]
  /** true | false | null (неопределено) */
  probable_relation_to_accident?: boolean | null
  /** связано | не связано | неопределённо */
  relation_to_accident_label?: string
  damage_recency?: string
  recency_basis_ru?: string
  dtp_relation_basis_ru?: string
}

export interface CaseDetails {
  id: number
  case_number: string
  status: string
  progress: number
  error_message?: string | null
  result_summary?: string | null
  result_docx_path?: string | null
  /** Отдельный DOCX: только ответы по вопросам 1 и 2 */
  result_questions_docx_path?: string | null
  result_json?: {
    damage_table?: {
      rows?: DamageRow[]
      summary?: {
        count: number
        extraction_mode?: "table" | "fallback_text" | "narrative_text" | "none"
      }
      warnings?: string[]
    }
    text_extraction?: {
      documents?: Array<{
        document_id?: number
        filename?: string
        warnings?: string[]
        is_text_extracted?: boolean
      }>
      summary?: Record<string, unknown>
    }
    question_2_final?: Question2Final
    reanalysis_diff?: ReanalysisDiff
    /** Итоговая таблица повреждений + источники по строке (после анализа). */
    export_damage_table?: ExportDamageTableRow[]
    photo_matches?: PhotoMatchEntry[]
    additional_photo_damages?: AdditionalPhotoDamageEntry[]
    damage_export_summary?: DamageExportSummary
    /** Только при ветке question_1_gpt: трассировка отличий GPT от rule-based анализа. */
    question_1_gpt_trace?: {
      input_candidates_count?: number
      output_candidates_count?: number
      excluded_rows?: Array<{ part: string; damage_description: string; reason: string }>
    }
    /** Визуальный анализ вложений; при сбое распаковки архива см. error_message / recommendations. */
    vision_analysis?: {
      analyzed_images_count?: number
      summary?: { total_findings?: number }
      error_message?: string | null
      warnings?: string[]
      recommendations?: string[]
      extraction_trace?: Array<Record<string, unknown>>
      archive_extraction_failed?: boolean
      archive_unpack_fatal?: boolean
      vision_evidence_usable?: boolean
      photo_analysis_blocked_reason?: string | null
      skipped_files?: Array<Record<string, unknown>>
    }
  }
  created_by: number
  created_at: string
  updated_at: string
}
