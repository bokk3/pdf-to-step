import { useEffect, useRef, useState } from 'react'
import type { DrawingInfo, DrawingLanguage, JobDetail, JobSummary, PartSpec, PipelineEvent, SheetSize } from '../types/partSpec'
export type { ComplexityReport, ComplexityVerdict } from '../types/partSpec'

export class ApiError extends Error {
  status: number
  detail: unknown
  constructor(status: number, detail: unknown) {
    super(typeof detail === 'string' ? detail : `HTTP ${status}`)
    this.status = status
    this.detail = detail
  }
}

let redirectingToLogin = false

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: init?.body instanceof FormData ? init.headers : { 'Content-Type': 'application/json', ...init?.headers },
  })
  if (res.status === 401 && typeof window !== 'undefined' && !window.location.pathname.startsWith('/auth/')) {
    if (!redirectingToLogin) {
      redirectingToLogin = true
      const next = `${window.location.pathname}${window.location.search}${window.location.hash}`
      window.location.assign(`/auth/login?next=${encodeURIComponent(next)}`)
    }
    throw new ApiError(401, 'Sessie verlopen — opnieuw inloggen.')
  }
  if (!res.ok) {
    let detail: unknown = res.statusText
    try {
      detail = (await res.json()).detail ?? detail
    } catch {
      /* not json */
    }
    throw new ApiError(res.status, detail)
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

export interface AuthMe {
  login: string
  name: string
  role: 'operator' | 'engineer' | 'admin'
  via_tailscale: boolean
  via_bridge: boolean
}

export interface ServiceHealthItem {
  status: string
  required: boolean
  detail?: string
  error?: string
  [key: string]: unknown
}

export interface Health {
  status: string
  version?: string
  deep?: boolean
  runtime?: { environment: 'docker' | 'native'; bind: string; uptime_s: number }
  summary?: {
    required: Record<string, number>
    optional: Record<string, number>
  }
  services?: {
    required: Record<string, ServiceHealthItem>
    optional: Record<string, ServiceHealthItem>
  }
  bind: string
  deepseek: {
    configured: boolean
    mock: boolean
    vision_model: string
    code_model: string
    thinking: string
    thinking_effective?: string
    thinking_dropped?: boolean
    thinking_dropped_reason?: string | null
    files_api: boolean
    reachable?: boolean
    error?: string
  }
  occt?: { ok: boolean; build123d?: string; ocp?: string; error?: string }
  critic_enabled: boolean
  max_heal_retries: number
  step_schema: string
}

/** Pydantic 422 detail -> readable lines. */
export function validationLines(e: unknown): string[] {
  if (e instanceof ApiError && Array.isArray(e.detail)) {
    return (e.detail as { loc: (string | number)[]; msg: string }[]).map((d) => `${d.loc.join('.')}: ${d.msg}`)
  }
  return [e instanceof Error ? e.message : String(e)]
}

export type UploadKind = 'pdf' | 'dxf' | 'step' | 'sketch' | 'image' | 'mesh'
export type ImageUploadMode = 'auto' | 'pdf' | 'sketch'

const UPLOAD_ENDPOINT: Record<UploadKind, string> = {
  pdf: '/api/jobs',
  dxf: '/api/jobs/from-dxf',
  step: '/api/jobs/from-step',
  sketch: '/api/jobs/from-sketch',
  image: '/api/jobs/from-image',
  mesh: '/api/jobs/from-mesh',
}

export function uploadKind(file: File): UploadKind | null {
  const n = file.name.toLowerCase()
  if (n.endsWith('.pdf') || file.type === 'application/pdf') return 'pdf'
  if (n.endsWith('.dxf')) return 'dxf'
  if (n.endsWith('.step') || n.endsWith('.stp')) return 'step'
  if (n.endsWith('.stl') || n.endsWith('.3mf')) return 'mesh'
  if (/^image\/(jpeg|png|webp|bmp)$/.test(file.type) || /\.(jpe?g|png|webp|bmp)$/.test(n)) return 'image'
  return null
}

export const api = {
  me: () => request<AuthMe>('/api/auth/me'),
  health: (deep = false) => request<Health>(`/api/health${deep ? '?deep=true' : ''}`),
  listJobs: () => request<JobSummary[]>('/api/jobs'),
  getJob: (id: string, version?: number | null) =>
    request<JobDetail>(`/api/jobs/${id}${version ? `?version=${version}` : ''}`),
  cancelJob: (id: string) =>
    request<{ job_id: string; status: string; already_cancelled?: boolean }>(`/api/jobs/${id}/cancel`, { method: 'POST' }),
  deleteJob: (id: string) => request<void>(`/api/jobs/${id}`, { method: 'DELETE' }),
  /** PDF -> vision pipeline; DXF / STEP -> deterministic intake; STL/3MF -> mesh intake; image -> smart intake. */
  upload: (file: File, kind: UploadKind = 'pdf', manufacturingMode: 'cnc' | 'fdm_print' = 'cnc') => {
    const fd = new FormData()
    fd.append('file', file)
    const base = UPLOAD_ENDPOINT[kind]
    const url = kind === 'mesh' ? base : `${base}?manufacturing_mode=${encodeURIComponent(manufacturingMode)}`
    return request<{ job_id: string; status: string; filename: string; resolved_mode?: string }>(url, {
      method: 'POST',
      body: fd,
    })
  },
  uploadImage: (file: File, mode: ImageUploadMode = 'auto', manufacturingMode: 'cnc' | 'fdm_print' = 'cnc') => {
    const fd = new FormData()
    fd.append('file', file)
    return request<{ job_id: string; status: string; filename: string; resolved_mode: 'pdf' | 'sketch' }>(
      `/api/jobs/from-image?mode=${encodeURIComponent(mode)}&manufacturing_mode=${encodeURIComponent(manufacturingMode)}`,
      { method: 'POST', body: fd },
    )
  },
  /** §7 PATCH /spec: deterministic rebuild, no AI call; returns the new version's state. */
  patchSpec: (id: string, spec: PartSpec) =>
    request<JobDetail>(`/api/jobs/${id}/spec`, { method: 'PATCH', body: JSON.stringify(spec) }),
  /** DRAWING_SPEC §6: (re)generate the EN ISO drawing of the current version, optional overrides. */
  generateDrawing: (
    id: string,
    overrides: { sheet_size?: SheetSize; scale?: string; language?: DrawingLanguage; section_view?: 'AUTO' | 'NONE'; version?: number } = {},
  ) =>
    request<DrawingInfo & { artifacts: Record<string, string> }>(`/api/jobs/${id}/drawing`, {
      method: 'POST',
      body: JSON.stringify(overrides),
    }),
  /** v1.5 "Mark verified": the operator confirms the current PartSpec (logged against the AI reading). */
  verify: (id: string) => request<{ verified: boolean; version: number }>(`/api/jobs/${id}/verify`, { method: 'POST' }),
  setupSheet: (id: string) =>
    request<{ artifacts: Record<string, string> }>(`/api/jobs/${id}/setup-sheet`, { method: 'POST' }),
  shopfloor: (id: string) => request<Shopfloor>(`/api/jobs/${id}/shopfloor`),
  listBatches: () => request<BatchStatus[]>('/api/batches'),
  getBatch: (id: string) => request<BatchStatus>(`/api/batches/${id}`),
  uploadBatch: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<{ batch_id: string; job_count: number; page_count: number }>('/api/batches', { method: 'POST', body: fd })
  },
  getTools: () => request<ToolLibrary>('/api/config/tools'),
  putTools: (lib: ToolLibrary) => request<ToolLibrary>('/api/config/tools', { method: 'PUT', body: JSON.stringify(lib) }),
  importTools: (file: File, replace: boolean) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<{ source: string; added: number; updated: number; skipped: string[]; total: number }>(`/api/config/tools/import-fusion?replace=${replace}`, { method: 'POST', body: fd })
  },
  // ---- v2.0 -----------------------------------------------------------------------------------
  setupPlan: (id: string) => request<SetupPlan & { version: number }>(`/api/jobs/${id}/setup-plan`),
  softjaws: (id: string, req: Partial<SoftjawRequest>) =>
    request<SoftjawReport>(`/api/jobs/${id}/softjaws`, { method: 'POST', body: JSON.stringify(req) }),
  getVises: () => request<{ schema_version: string; vises: ViseSpec[] }>('/api/config/vises'),
  putVises: (lib: { schema_version: string; vises: ViseSpec[] }) =>
    request<{ schema_version: string; vises: ViseSpec[] }>('/api/config/vises', { method: 'PUT', body: JSON.stringify(lib) }),
  partRevisions: (pn: string) =>
    request<{ part_number: string; revisions: PartRevision[]; by_revision: string[] }>(`/api/parts/${encodeURIComponent(pn)}/revisions`),
  revisionDiff: (job_old_id: string, job_new_id: string) =>
    request<RevisionDiffReport>('/api/revisions/diff', { method: 'POST', body: JSON.stringify({ job_old_id, job_new_id }) }),
  quote: (id: string, req: Partial<QuoteRequest>) =>
    request<QuoteBreakdown>(`/api/jobs/${id}/quote`, { method: 'POST', body: JSON.stringify(req) }),
  getRates: () => request<ShopRates>('/api/config/shop-rates'),
  putRates: (r: ShopRates) => request<ShopRates>('/api/config/shop-rates', { method: 'PUT', body: JSON.stringify(r) }),
  // ---- v2.5 ---------------------------------------------------------------------------------
  listTemplates: () => request<TemplateSummary[]>('/api/templates'),
  getTemplate: (id: string) => request<TemplateDefinition>(`/api/templates/${id}`),
  previewTemplate: (id: string, params: Record<string, unknown>) =>
    request<TemplatePreview>(`/api/templates/${id}/preview`, { method: 'POST', body: JSON.stringify({ params }) }),
  instantiateTemplate: (id: string, params: Record<string, unknown>) =>
    request<{ job_id: string }>(`/api/templates/${id}/instantiate`, { method: 'POST', body: JSON.stringify({ params }) }),
  templateFromJob: (jobId: string, body: { template_id: string; name: string; category?: string; description?: string;
    parameters: { path: string; key: string; label?: string }[] }) =>
    request<{ template_id: string }>(`/api/templates/from-job/${jobId}`, { method: 'POST', body: JSON.stringify(body) }),
  blankJob: (stock?: { length_x?: number; width_y?: number; thickness_z?: number; manufacturing_mode?: 'cnc' | 'fdm_print' }) =>
    request<{ job_id: string }>('/api/jobs/blank', { method: 'POST', body: JSON.stringify(stock ?? {}) }),
  dashboard: (days: number, promptVersion?: string) =>
    request<AccuracyDashboard>(`/api/feedback/dashboard?days=${days}${promptVersion ? `&prompt_version=${encodeURIComponent(promptVersion)}` : ''}`),
  corrections: (limit = 50, offset = 0) =>
    request<{ total: number; items: CorrectionRow[] }>(`/api/feedback/corrections?limit=${limit}&offset=${offset}`),
  promote: (correctionId: number, operator_lesson: string, tags: string[]) =>
    request<{ case_id: string }>(`/api/feedback/${correctionId}/promote`, { method: 'POST', body: JSON.stringify({ operator_lesson, tags }) }),
  prompts: () => request<{ versions: PromptVersion[] }>('/api/prompts'),
  activatePrompt: (v: string) => request<{ versions: PromptVersion[] }>(`/api/prompts/${encodeURIComponent(v)}/activate`, { method: 'POST' }),
  runGoldenBench: (few_shot: string[]) =>
    request<{ run_id: string; status: string }>('/api/benchmarks/run-golden', { method: 'POST', body: JSON.stringify({ few_shot }) }),
  benchStatus: (runId: string) => request<{ run_id: string; status: string; report?: unknown }>(`/api/benchmarks/${runId}`),
  // ---- v6.5 Closed-Loop Shopfloor Calibration ---------------------------------------------------------
  getCalibrationDashboard: (days = 90) => request<CalibrationDashboard>(`/api/calibration/dashboard?days=${days}`),
  logCycleTime: (body: CycleTimeLogCreate) =>
    request<CycleTimeLogRecord>('/api/calibration/cycle-logs', { method: 'POST', body: JSON.stringify(body) }),
  applyCalibration: (body: CalibrationApplyRequest) =>
    request<CalibrationAuditRecord>('/api/calibration/apply', { method: 'POST', body: JSON.stringify(body) }),
  reextract: (id: string, hint: string) =>
    request<{ job_id: string; status: string }>(`/api/jobs/${id}/reextract`, {
      method: 'POST',
      body: JSON.stringify({ hint: hint || null }),
    }),
  // ---- v3.0 NC / QC / Integrations / Kiosk -----------------------------------------------------------
  getAuthMe: () => request<TailscaleUser>('/api/auth/me'),
  getMachines: () => request<MachineProfileLibrary>('/api/machines'),
  putMachines: (lib: MachineProfileLibrary) =>
    request<MachineProfileLibrary>('/api/machines', { method: 'PUT', body: JSON.stringify(lib) }),
  generateNc: (jobId: string, body: { setup_index: number; machine_profile_id: string; allow_placeholder_tools?: boolean; version?: number }) =>
    request<NCProgramResult>(`/api/jobs/${jobId}/nc/generate`, { method: 'POST', body: JSON.stringify(body) }),
  listJobNc: (jobId: string) => request<NCArtifactSummary[]>(`/api/jobs/${jobId}/nc`),
  lookupIso286: (nominal: number, fit: string) =>
    request<ISO286LookupResponse>(`/api/iso286/lookup?nominal=${encodeURIComponent(nominal)}&fit=${encodeURIComponent(fit)}`),
  getQcPlan: (jobId: string, version?: number) =>
    request<QCInspectionPlan>(`/api/jobs/${jobId}/qc/plan${version ? `?version=${version}` : ''}`),
  listQcSessions: (jobId: string) => request<QCSessionSummary[]>(`/api/jobs/${jobId}/qc/sessions`),
  createQcSession: (jobId: string, body: { serial_number: string; batch_id?: string | null; notes?: string | null }) =>
    request<QCSessionDetail>(`/api/jobs/${jobId}/qc/sessions`, { method: 'POST', body: JSON.stringify(body) }),
  getQcSession: (sessionId: string) => request<QCSessionDetail>(`/api/qc/sessions/${sessionId}`),
  patchQcMeasurements: (
    sessionId: string,
    body: { measurements: { balloon_id: string; measured_mm?: number | null; bool_result?: boolean | null; instrument?: string | null; waived?: boolean }[]; notes?: string | null },
  ) => request<QCSessionDetail>(`/api/qc/sessions/${sessionId}/measurements`, { method: 'PATCH', body: JSON.stringify(body) }),
  watchfolderStatus: () => request<WatchfolderStatus>('/api/integrations/watchfolder/status'),
  watchfolderScan: () => request<{ processed: number; results: unknown[] }>('/api/integrations/watchfolder/scan', { method: 'POST' }),
  getWebhooks: () => request<WebhookConfigFile>('/api/integrations/webhooks'),
  putWebhooks: (cfg: WebhookConfigFile) =>
    request<WebhookConfigFile>('/api/integrations/webhooks', { method: 'PUT', body: JSON.stringify(cfg) }),
  listWebhookDeliveries: () => request<WebhookDeliveryRecord[]>('/api/integrations/webhooks/deliveries'),
  testWebhook: (body: { webhook_id?: string; url?: string; secret?: string }) =>
    request<WebhookDeliveryRecord>('/api/integrations/webhooks/test', { method: 'POST', body: JSON.stringify(body) }),
  retryWebhookDelivery: (deliveryId: string) =>
    request<WebhookDeliveryRecord>(`/api/integrations/webhooks/deliveries/${deliveryId}/retry`, { method: 'POST' }),
  kioskJobs: (q = '') => request<KioskJobItem[]>(`/api/kiosk/jobs${q ? `?q=${encodeURIComponent(q)}` : ''}`),
  // ---- v3.5 3-Tier Hybrid CAM Engine -----------------------------------------------------------------
  getCamHealth: () => request<Record<CAMBackendId, CAMHealthStatus>>('/api/cam/health'),
  getCamConfig: () => request<CAMConfig>('/api/cam/config'),
  putCamConfig: (cfg: CAMConfig) => request<CAMConfig>('/api/cam/config', { method: 'PUT', body: JSON.stringify(cfg) }),
  recommendCam: (jobId: string, setupIndex = 1) =>
    request<CAMRecommendation>(`/api/jobs/${jobId}/cam/recommend?setup_index=${setupIndex}`),
  runCam: (
    jobId: string,
    body: {
      setup_index: number
      backend: CAMBackendId
      machine_profile_id: string
      strategy_preset?: 'standard' | 'adaptive_rough_finish' | 'surface_3d'
      fusion_template_name?: string | null
      allow_placeholder_tools?: boolean
    },
  ) => request<CAMTaskRecord>(`/api/jobs/${jobId}/cam/run`, { method: 'POST', body: JSON.stringify(body) }),
  listCamTasks: (jobId: string) => request<CAMTaskRecord[]>(`/api/jobs/${jobId}/cam/tasks`),
  getQuotingRates: () => request<QuotingRates>('/api/quoting-rates-v2'),
  getCamTaskProgress: (jobId: string, taskId: string) =>
    request<CamProgress>(`/api/jobs/${jobId}/cam/tasks/${taskId}/progress`),
  getCamBackplot: (jobId: string, taskId: string) =>
    request<Backplot>(`/api/jobs/${jobId}/cam/tasks/${taskId}/backplot`),
  getFusionTemplates: () => request<{ templates_dir: string; templates: string[] }>('/api/cam/fusion/templates'),
  syncToolsFreecad: () => request<{ toolbits_dir: string; library_file: string; tool_count: number }>('/api/tools/sync-freecad', { method: 'POST' }),
  // ---- v4.0 STEP + PDF Dual-Input, XCAF Annotator, Complexity Gatekeeper & 3D-DFM ---------------------
  uploadDualInput: (stepFile: File, pdfFile: File, material?: string) => {
    const fd = new FormData()
    fd.append('step_file', stepFile)
    fd.append('pdf_file', pdfFile)
    if (material && material.trim()) fd.append('material', material.trim())
    return request<JobDetail & { inventory: StepGeometryInventory; bindings: DualInputBindingResult; dfm_3d: Dfm3DReport }>(
      '/api/jobs/dual-input',
      { method: 'POST', body: fd },
    )
  },
  attachStep: (jobId: string, stepFile: File, material?: string) => {
    const fd = new FormData()
    fd.append('step_file', stepFile)
    if (material && material.trim()) fd.append('material', material.trim())
    return request<JobDetail & { inventory: StepGeometryInventory; bindings: DualInputBindingResult; dfm_3d: Dfm3DReport }>(
      `/api/jobs/${jobId}/attach-step`,
      { method: 'POST', body: fd },
    )
  },
  force25D: (jobId: string) =>
    request<{ job_id: string; status: string; forced_2_5d: boolean }>(`/api/jobs/${jobId}/force-2-5d`, { method: 'POST' }),
  getDualInventory: (jobId: string) =>
    request<{
      job_id: string
      inventory: StepGeometryInventory
      annotations: PdfAnnotationSet | null
      preview_faces_url: string
      face_map_url: string
    }>(`/api/jobs/${jobId}/dual-input/inventory`),
  getDualBindings: (jobId: string) => request<DualInputBindingResult>(`/api/jobs/${jobId}/dual-input/bindings`),
  patchDualBinding: (
    jobId: string,
    calloutId: string,
    body: { status: 'USER_CONFIRMED' | 'REJECTED'; bound_face_indices: number[]; match_reason?: string },
  ) =>
    request<DualInputBindingResult>(`/api/jobs/${jobId}/dual-input/bindings/${encodeURIComponent(calloutId)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  exportDualXcaf: (jobId: string) =>
    request<{ job_id: string; annotated_step_url: string; colored_faces: Record<string, number>; qc_items_count: number }>(
      `/api/jobs/${jobId}/dual-input/export-xcaf`,
      { method: 'POST' },
    ),
  getDfm3D: (jobId: string) => request<Dfm3DReport>(`/api/jobs/${jobId}/dfm-3d`),
  // ---- v4.5 Turn-Mill & Rotational Geometry (PartSpec v3.0) -----------------------------------------
  getLathes: () => request<LatheProfileLibrary>('/api/lathes'),
  validateTurnMillProfile: (revolve_profile: RevolveProfile, lathe_profile_id = 'lathe_fanuc_2ax') =>
    request<ProfileValidationResult>('/api/turn-mill/validate-profile', {
      method: 'POST',
      body: JSON.stringify({ revolve_profile, lathe_profile_id }),
    }),
  createTurnMillJob: (part_spec_v3: PartSpecV3, lathe_profile_id = 'lathe_fanuc_2ax') =>
    request<JobDetail & TurnMillCompileResponse>('/api/jobs/turn-mill', {
      method: 'POST',
      body: JSON.stringify({ part_spec_v3, lathe_profile_id }),
    }),
  uploadTurnMillPdf: (file: File, lathe_profile_id = 'lathe_fanuc_2ax') => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('lathe_profile_id', lathe_profile_id)
    return request<JobDetail & TurnMillCompileResponse>('/api/jobs/from-turn-mill-pdf', {
      method: 'POST',
      body: fd,
    })
  },
  getTurnMillState: (jobId: string) => request<TurnMillState>(`/api/jobs/${jobId}/turn-mill/state`),
  compileTurnMill: (jobId: string, part_spec_v3: PartSpecV3 | null, lathe_profile_id = 'lathe_fanuc_2ax') =>
    request<TurnMillCompileResponse>(`/api/jobs/${jobId}/turn-mill/compile`, {
      method: 'POST',
      body: JSON.stringify({ part_spec_v3, lathe_profile_id }),
    }),
  generateTurnMillNc: (
    jobId: string,
    body: { lathe_profile_id: string; pgm_number?: string; allow_small_bore_override?: boolean },
  ) =>
    request<TurningNCResult>(`/api/jobs/${jobId}/turn-mill/nc`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  // ---- v4.8 5-Axis Accessibility, Multi-Setup Fusion Handoff & Quoting v2 ---------------------------
  runAccessibility: (jobId: string, kinematics?: Partial<KinematicConfig>) =>
    request<AccessibilityReport>(`/api/jobs/${jobId}/accessibility`, {
      method: 'POST',
      body: JSON.stringify(kinematics ? { kinematics } : {}),
    }),
  getAccessibility: (jobId: string) => request<AccessibilityReport>(`/api/jobs/${jobId}/accessibility`),
  planMultiSetup: (jobId: string, body: { prefer_turnmill_cy?: boolean } = {}) =>
    request<MultiSetupPlan>(`/api/jobs/${jobId}/multi-setup/plan`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  getMultiSetup: (jobId: string) => request<MultiSetupState>(`/api/jobs/${jobId}/multi-setup`),
  sendMultiSetupToFusion: (
    jobId: string,
    body: { machine_profile_id?: string; prefer_turnmill_cy?: boolean; plan?: MultiSetupPlan } = {},
  ) =>
    request<MultiSetupHandoffStatus>(`/api/jobs/${jobId}/multi-setup/send-to-fusion`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  approveMultiSetupHandoff: (jobId: string, handoffId: string, checked_item_ids: string[] = []) =>
    request<MultiSetupHandoffStatus>(`/api/jobs/${jobId}/multi-setup/${encodeURIComponent(handoffId)}/approve`, {
      method: 'POST',
      body: JSON.stringify({ checked_item_ids }),
    }),
  computeQuoteV2: (jobId: string, body: { material?: string; prefer_turnmill_cy?: boolean } = {}) =>
    request<MultiMachineQuoteResult>(`/api/jobs/${jobId}/quote-v2`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  getQuoteV2: (jobId: string) => request<MultiMachineQuoteResult>(`/api/jobs/${jobId}/quote-v2`),
  // v5.0 Parametric 3D Product Families & Local FEM Pre-Check
  listFamilies: () => request<FamiliesCatalogResponse>('/api/families'),
  intakeFamilyParams: (familyId: FamilyId, text: string, file?: File | null) => {
    if (file) {
      const fd = new FormData()
      fd.append('text', text)
      fd.append('file', file)
      return request<FamilyIntakeResult>(`/api/families/${encodeURIComponent(familyId)}/intake`, {
        method: 'POST',
        body: fd,
      })
    }
    return request<FamilyIntakeResult>(`/api/families/${encodeURIComponent(familyId)}/intake`, {
      method: 'POST',
      body: JSON.stringify({ text }),
    })
  },
  validateFamilyParams: (familyId: FamilyId, params: Record<string, unknown>) =>
    request<FamilyValidateResponse>(`/api/families/${encodeURIComponent(familyId)}/validate`, {
      method: 'POST',
      body: JSON.stringify(params),
    }),
  buildFamilyPart: (familyId: FamilyId, params: Record<string, unknown>) =>
    request<FamilyBuildResponse>(`/api/families/${encodeURIComponent(familyId)}/build`, {
      method: 'POST',
      body: JSON.stringify(params),
    }),
  runFemPrecheck: (jobId: string, body: { prefer_calculix?: boolean; params_override?: Record<string, unknown> } = {}) =>
    request<FemPrecheckResponse>(`/api/jobs/${jobId}/fem-precheck`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  getFemPrecheck: (jobId: string) => request<FemPrecheckResponse>(`/api/jobs/${jobId}/fem-precheck`),
  // v5.5 Standardized 7-Step CAM SOP Engine
  listCamSops: () => request<{ sops_dir: string; recipes: SOPRecipe[] }>('/api/cam/sops'),
  previewCamSop: (
    jobId: string,
    body: {
      sop_id?: string | null
      setup_index?: number
      clamp_bite_mm?: number | null
      machine_profile_id?: string | null
      step_overrides?: Record<string, unknown>
    } = {},
  ) =>
    request<SOPPreviewResponse>(`/api/jobs/${jobId}/cam/sop/preview`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  runCamSop: (
    jobId: string,
    body: {
      backend: 'freecad_headless' | 'fusion_bridge'
      sop_id?: string | null
      setup_index?: number
      clamp_bite_mm?: number | null
      machine_profile_id?: string | null
      step_overrides?: Record<string, unknown>
    },
  ) =>
    request<SOPRunResponse>(`/api/jobs/${jobId}/cam/sop/run`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listCamSopRuns: (jobId: string) => request<SOPRunHistoryItem[]>(`/api/jobs/${jobId}/cam/sop/runs`),
  // ---- 3D Printing (FDM / Prusa) ----
  getPrintHealth: () => request<PrintHealth>('/api/print/health'),
  getPrinters: () => request<PrinterLibrary>('/api/printers'),
  putPrinters: (lib: PrinterLibrary) =>
    request<PrinterLibrary>('/api/printers', { method: 'PUT', body: JSON.stringify(lib) }),
  getFilaments: () => request<FilamentLibrary>('/api/filaments'),
  putFilaments: (lib: FilamentLibrary) =>
    request<FilamentLibrary>('/api/filaments', { method: 'PUT', body: JSON.stringify(lib) }),
  setManufacturingMode: (jobId: string, manufacturing_mode: 'cnc' | 'fdm_print') =>
    request<JobDetail>(`/api/jobs/${jobId}/manufacturing-mode`, {
      method: 'PATCH',
      body: JSON.stringify({ manufacturing_mode }),
    }),
  getPrintAnalysis: (jobId: string, printerId = '', filamentId = '') =>
    request<PrintAnalysisReport>(
      `/api/jobs/${jobId}/print/analysis?printer_id=${encodeURIComponent(printerId)}&filament_id=${encodeURIComponent(filamentId)}`,
    ),
  analyzePrint: (jobId: string, settings: Partial<PrintSettings>) =>
    request<PrintAnalysisReport>(`/api/jobs/${jobId}/print/analyze`, {
      method: 'POST',
      body: JSON.stringify(settings),
    }),
  repairMesh: (jobId: string, body: { fill_holes?: boolean; fix_normals?: boolean; scale_factor?: number }) =>
    request<{ job: JobDetail; notes: string[]; analysis: PrintAnalysisReport }>(`/api/jobs/${jobId}/print/repair`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  exportPrintFiles: (jobId: string, settings: Partial<PrintSettings>) =>
    request<PrintExportResponse>(`/api/jobs/${jobId}/print/export`, {
      method: 'POST',
      body: JSON.stringify(settings),
    }),
  slicePrint: (jobId: string, settings: Partial<PrintSettings>, preferCli = true) =>
    request<PrintSliceResult>(`/api/jobs/${jobId}/print/slice?prefer_cli=${preferCli ? 'true' : 'false'}`, {
      method: 'POST',
      body: JSON.stringify(settings),
    }),
  listPrintRuns: (jobId: string) => request<PrintRunRecord[]>(`/api/jobs/${jobId}/print/runs`),
  quotePrint: (jobId: string, settings: Partial<PrintSettings>) =>
    request<PrintQuoteResult>(`/api/jobs/${jobId}/print/quote`, {
      method: 'POST',
      body: JSON.stringify(settings),
    }),
  sendToPrinter: (
    jobId: string,
    body: { printer_id: string; artifact_key?: string; start_print?: boolean; api_key_override?: string },
  ) =>
    request<PrinterSendResponse>(`/api/jobs/${jobId}/print/send-to-printer`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  sendToPrusaLink: (
    jobId: string,
    body: { printer_id: string; artifact_key?: string; start_print?: boolean; api_key_override?: string },
  ) =>
    request<PrinterSendResponse>(`/api/jobs/${jobId}/print/send-to-printer`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  // ---- 3D Printer Fleet Manager & Print Queue ----
  getFleetStatus: () => request<FleetStatusResponse>('/api/fleet/status'),
  controlPrinter: (
    printerId: string,
    body: { action: PrinterControlAction; api_key_override?: string },
  ) =>
    request<PrinterControlResponse>(`/api/printers/${encodeURIComponent(printerId)}/control`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  setPrinterBedClear: (printerId: string, bed_clear: boolean) =>
    request<{ printer_id: string; bed_clear: boolean }>(`/api/printers/${encodeURIComponent(printerId)}/bed-clear`, {
      method: 'POST',
      body: JSON.stringify({ bed_clear }),
    }),
  listPrintQueue: (includeDone = true, pollLive = false) =>
    request<PrintQueueItemView[]>(
      `/api/print/queue?include_done=${includeDone ? 'true' : 'false'}&poll_live=${pollLive ? 'true' : 'false'}`,
    ),
  enqueuePrintJob: (body: {
    job_id: string
    printer_id?: string
    filament_id?: string
    copies?: number
    priority?: number
    notes?: string
    settings?: Record<string, unknown>
  }) =>
    request<PrintQueueItemView>('/api/print/queue', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  patchPrintQueueItem: (
    queueId: string,
    body: {
      printer_id?: string
      filament_id?: string
      copies?: number
      copies_completed?: number
      priority?: number
      status?: PrintQueueStatus
      notes?: string
      increment_completed?: boolean
    },
  ) =>
    request<PrintQueueItemView>(`/api/print/queue/${encodeURIComponent(queueId)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  deletePrintQueueItem: (queueId: string) =>
    request<{ ok: boolean }>(`/api/print/queue/${encodeURIComponent(queueId)}`, { method: 'DELETE' }),
  dispatchPrintQueueItem: (
    queueId: string,
    body: { printer_id?: string; confirm_bed_clear?: boolean; api_key_override?: string; artifact_key?: string } = {},
  ) =>
    request<{ ok: boolean; send: PrinterSendResponse; queue_item: PrintQueueItemView }>(
      `/api/print/queue/${encodeURIComponent(queueId)}/dispatch`,
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
    ),
}

/**
 * Subscribe to a job's SSE stream (`event: stage`). Replays history, then streams live;
 * EventSource reconnects with Last-Event-ID. Bump `epoch` to resubscribe after a job restarts.
 */
export function useJobEvents(jobId: string | null, epoch: number, onEvent?: (e: PipelineEvent) => void, onEnd?: () => void) {
  const [events, setEvents] = useState<PipelineEvent[]>([])
  const [live, setLive] = useState(false)
  const cb = useRef({ onEvent, onEnd })
  cb.current = { onEvent, onEnd }

  useEffect(() => {
    setEvents([])
    if (!jobId) return
    const es = new EventSource(`/api/jobs/${jobId}/events`)
    const seen = new Set<number>()
    es.onopen = () => setLive(true)
    es.addEventListener('stage', (msg) => {
      const ev = JSON.parse((msg as MessageEvent).data) as PipelineEvent
      if (seen.has(ev.id)) return
      seen.add(ev.id)
      setEvents((prev) => [...prev, ev])
      cb.current.onEvent?.(ev)
    })
    es.addEventListener('end', () => {
      setLive(false)
      es.close()
      cb.current.onEnd?.()
    })
    es.onerror = () => setLive(false)
    return () => {
      es.close()
      setLive(false)
    }
  }, [jobId, epoch])

  return { events, live }
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

// ---- v1.5 shopfloor / batches / tool library ------------------------------------------------------
export interface CamColorInfo { name: string; hex: string; meaning: string }
export interface ShopfloorFeature {
  id: string
  type: string
  face: string | null
  label: string
  category: string
  tolerance: string | null
  ra_um: number | null
  anchors: [number, number, number][]
  tools: { operation: string; tool_id: string; tool_name: string; diameter_mm: number }[]
  issues: { status: string; operation: string; message: string; suggested_fix: string | null }[]
}
export interface Shopfloor {
  job_id: string
  version: number
  filename: string
  status: string
  verified_at: number | null
  part_name: string
  material: string
  general_tolerance: string
  datum_origin: string
  bbox: { min: [number, number, number]; max: [number, number, number] }
  stock_recommendation: { profile_label: string; recommended_blank_mm: { x: number; y: number; z: number }; raw_mass_kg: number | null } | null
  palette: Record<string, CamColorInfo>
  color_counts: Record<string, number>
  features: ShopfloorFeature[]
  artifacts: Record<string, string>
}
export interface BatchJob {
  job_id: string
  part_number: string | null
  filename: string
  pages: number[]
  status: string
  progress: number
  message: string | null
  running: boolean
  current_version: number | null
  dfm: { passed: boolean; errors: number; warnings: number; needs_review: boolean } | null
}
export interface BatchStatus {
  batch_id: string
  filename: string
  status: string
  message: string | null
  page_count: number
  created_at: number
  job_count: number
  ready_count: number
  finished_count: number
  progress: number
  jobs: BatchJob[]
}
export interface ToolSpec {
  id: string
  name: string
  tool_type: string
  diameter_mm: number
  flute_length_mm: number
  overall_length_mm?: number | null
  corner_radius_mm: number
  flutes: number
  materials: string[]
  thread_spec?: string | null
  tolerance_class?: string | null
  in_magazine: boolean
  notes?: string
}
export interface ToolLibrary { schema_version: string; tools: ToolSpec[] }

/** Batch SSE (`event: batch` snapshots until `end`). */
export function useBatchEvents(batchId: string | null, onSnap: (s: BatchStatus) => void) {
  const cb = useRef(onSnap)
  cb.current = onSnap
  useEffect(() => {
    if (!batchId) return
    const es = new EventSource(`/api/batches/${batchId}/events`)
    es.addEventListener('batch', (m) => cb.current(JSON.parse((m as MessageEvent).data) as BatchStatus))
    es.addEventListener('end', () => es.close())
    return () => es.close()
  }, [batchId])
}
// ---- v2.0 setup plan / softjaws / revisions / quotes ---------------------------------------------
export interface SetupStep {
  index: number
  normals: [number, number, number][]
  faces: string[]
  feature_ids: string[]
  deck_off: boolean
  clamping: string
  workholding: 'vise_hardjaws' | 'vise_softjaws' | 'vise_5axis'
}
export interface SetupPlan {
  min_setups_3axis: number
  min_setups_5axis_3plus2: number
  deck_off_required: boolean
  softjaws_recommended: boolean
  setups_3axis: SetupStep[]
  setups_5axis_3plus2: SetupStep[]
  notes: string[]
}
export interface ViseSpec {
  id: string
  name: string
  jaw_width_mm: number
  jaw_height_mm: number
  jaw_depth_mm: number
  max_opening_mm: number
  bolt_spacing_mm: number
  bolt_height_from_bottom_mm: number
  bolt_clearance_dia_mm: number
  bolt_cbore_dia_mm: number
  bolt_cbore_depth_mm: number
  default_jaw_gap_mm: number
}
export interface SoftjawRequest {
  vise_id: string
  op2_flip_axis: 'X' | 'Y'
  z_rotation_deg: 0 | 90
  grip_depth_mm: number
  xy_clearance_mm: number
  dogbone_radius_mm: number
  jaw_gap_mm: number | null
  jaw_material: 'aluminum_6082' | 'steel_c45'
}
export interface SoftjawCheck {
  code: string
  passed: boolean
  blocking: boolean
  value_mm: number | null
  limit_mm: number | null
  message: string
}
export interface SoftjawReport {
  job_id: string
  version: number
  passed: boolean
  checks: SoftjawCheck[]
  jaw_blank_mm: [number, number, number]
  part_envelope_mm: [number, number, number]
  cavity_depth_y_mm: number
  dogbones: [number, number][]
  part_offset_mm: [number, number, number]
  recommended_tool: { tool_id: string; tool_name: string; diameter_mm: number; flute_length_mm: number } | null
  urls?: Record<string, string>
}
export interface PartRevision {
  job_id: string
  filename: string
  revision: string | null
  status: string
  current_version: number
  created_at: number
}
export type ChangeCategory = 'BREAKING_CAM' | 'GEOMETRY_CHANGE' | 'METADATA_ONLY'
export interface FeatureDiffItem {
  category: ChangeCategory
  change: string
  scope: string
  feature_type: string | null
  id_old: string | null
  id_new: string | null
  face: string | null
  moved_mm: number | null
  fields: { path: string; before: unknown; after: unknown }[]
  message: string
}
export interface RevisionDiffReport {
  diff_id: string
  job_old_id: string
  job_new_id: string
  version_old: number
  version_new: number
  part_number: string | null
  revision_old: string | null
  revision_new: string | null
  overall: ChangeCategory | 'IDENTICAL'
  counts: Record<string, number>
  volumes: { old_mm3: number; new_mm3: number; added_mm3: number; removed_mm3: number; unchanged_mm3: number } | null
  items: FeatureDiffItem[]
  urls: Record<string, string>
}
export type MachineType = '3axis_vmc' | '5axis_3plus2'
export interface QuoteRequest {
  quantities: number[]
  custom_quantity: number | null
  machine_type: MachineType
  include_softjaws: boolean | null
  margin_pct: number | null
}
export interface QuoteLine { key: string; label: string; value: number; unit: string; formula: string }
export interface PriceBreak { quantity: number; unit_cost: number; unit_price: number; total_price: number; setup_share: number }
export interface MachineQuote {
  machine_type: MachineType
  label: string
  hourly_rate: number
  setups: number
  t_setup_min: number
  t_cycle_min: number
  t_load_unload_min: number
  lines: QuoteLine[]
  price_breaks: PriceBreak[]
}
export interface QuoteBreakdown {
  job_id: string
  version: number
  currency: string
  margin_pct: number
  material_group: string
  include_softjaws: boolean
  c_mat: number
  material_lines: QuoteLine[]
  machines: Record<MachineType, MachineQuote>
  selected: MachineType
  cheaper: MachineType | null
  notes: string[]
  exports: Record<'pdf' | 'csv', string>
}
export interface ShopRates {
  schema_version: string
  currency: string
  machines: Record<MachineType, { label: string; hourly_rate: number; tool_change_sec: number; load_unload_sec: number }>
  setup_minutes: { base_cam_programming: number; per_3axis_setup: number; per_5axis_setup: number; mill_softjaws_pair: number }
  materials: Record<string, { price_per_kg: number; mrr_cm3_per_min: number; finish_min_per_100cm2: number; hole_sec_base: number;
    tap_sec: number; ream_sec: number; chip_load_efficiency: number }>
  saw_waste_factor: number
  margin_pct_default: number
  fine_finish_factor: number
}
// ---- v2.5 templates / feedback --------------------------------------------------------------------------
export interface TemplateSummary { template_id: string; name: string; name_nl: string | null; category: string; description: string; origin: string; parameter_count: number }
export interface TemplateParameter {
  key: string; label: string; label_nl: string | null; type: 'number' | 'integer' | 'enum' | 'boolean'
  default: unknown; min: number | null; max: number | null; step: number | null; unit: string | null; options: unknown[] | null
}
export interface TemplateDefinition extends Omit<TemplateSummary, 'parameter_count'> { parameters: TemplateParameter[] }
export interface TemplateError { key: string | null; message_en: string; message_nl: string }
export interface TemplatePreview { template_id: string; ok: boolean; params: Record<string, unknown>; errors: TemplateError[]; part_spec: PartSpec | null }
export interface FeatureTypeMetric { feature_type: string; verified_count: number; ai_count: number; matched: number;
  exact_match_rate: number | null; precision: number | null; recall: number | null; mae_mm: number | null }
export interface FailureMode { tag: string; feature_type: string; field: string | null; kind: string; occurrences: number; jobs: number;
  rate: number | null; message: string; promoted_to_golden: number }
export interface AccuracyDashboard {
  window_days: number; prompt_version: string | null; active_prompt_version: string; total_verified_jobs: number
  untouched_verified_jobs: number; untouched_pass_rate: number | null; golden_cases_count: number
  by_feature_type: FeatureTypeMetric[]; top_failure_modes: FailureMode[]; by_prompt_version: Record<string, { verified: number; untouched_pass_rate: number | null }>
}
export interface CorrectionRow {
  id: number; job_id: string; version: number; action: string; created_at: number; was_modified: boolean
  changed_feature_types: string[]; field_diffs: { path: string; before: unknown; after: unknown; change?: string }[]
  filename: string | null; prompt_version: string | null; has_ai_reading: boolean; golden_case_id: string | null
}
export interface PromptVersion { version: string; created_at: string; notes: string; is_active: boolean; system_appendix: string; last_benchmark_score: Record<string, unknown> | null }

// ---- v3.0 CNC Bridge, EN ISO 286 QC, Integrations & Kiosk -------------------------------------------
export interface TailscaleUser { login: string; name: string; role: 'operator' | 'engineer' | 'admin'; via_tailscale: boolean }
export interface MachineProfile {
  id: string; name: string; dialect: 'heidenhain_klartext' | 'iso_gcode'; file_extension: '.h' | '.nc' | '.ngc' | '.gcode'
  axes: number; supports_tilted_planes: boolean; tilted_plane_syntax: string | null
  max_rpm: number; max_feed_mm_min: number; rapid_z_clearance_mm: number; setup_clearance_mm: number
  default_preset_number?: number; default_work_offset?: string
  travel_limits_mm: { x: number; y: number; z: number }
  coolant_m_code: string; coolant_off_m_code: string; spindle_cw_m_code: string; program_end_m_code: string
}
export interface MachineProfileLibrary { schema_version: string; profiles: MachineProfile[] }
export interface UsedToolSummary {
  tool_number: number; tool_id: string; description: string; diameter_mm: number; rpm: number; feed_mm_min: number; is_placeholder: boolean
}
export interface NCArtifactSummary {
  id: string; job_id: string; setup_index: number; machine_profile_id: string; dialect: string
  filename: string; warnings: string[]; created_by: string; created_at: string; download_url: string
}
export interface NCProgramResult {
  artifact_id: string; job_id: string; setup_index: number; machine_profile_id: string; machine_name: string
  dialect: string; filename: string; code: string; line_count: number; warnings: string[]
  used_tools: UsedToolSummary[]; operations_count: number; created_by: string; created_at: string
  download_url: string; safety_banner: string
}
export interface ISO286LookupResponse {
  nominal_mm: number; fit_class: string; kind: 'hole' | 'shaft'
  upper_dev_um: number; lower_dev_um: number; max_mm: number; min_mm: number
  tolerance_width_um: number; mean_mm: number
}
export interface QCSpecItem {
  balloon_id: string; feature_id: string | null; label: string; check_type: 'dimension' | 'thread_gauge' | 'visual'
  nominal_mm: number | null; tolerance_class: string | null; upper_dev_um: number | null; lower_dev_um: number | null
  min_mm: number | null; max_mm: number | null; suggested_instrument: string; quantity: number
  face: string | null; critical: boolean; notes: string | null
}
export interface QCInspectionPlan {
  job_id: string; version: number; part_name: string; part_number: string | null
  revision: string | null; material: string | null; general_tolerance: string; items: QCSpecItem[]
}
export interface QCMeasurementRecord {
  id: string; session_id: string; balloon_id: string; feature_id: string | null; label: string | null
  check_type: 'dimension' | 'thread_gauge' | 'visual'; nominal_mm: number | null; tolerance_class: string | null
  min_mm: number | null; max_mm: number | null; measured_mm: number | null; deviation_um: number | null
  bool_result: boolean | null; instrument: string | null; status: 'PENDING' | 'PASS' | 'FAIL' | 'WAIVED'; recorded_at: string
}
export interface QCSessionSummary {
  id: string; job_id: string; batch_id: string | null; serial_number: string; inspector: string
  overall_status: 'IN_PROGRESS' | 'PASSED' | 'FAILED'; notes: string | null
  created_at: string; completed_at: string | null
  passed_count: number; failed_count: number; total_items: number; report_pdf_url: string
}
export interface QCSessionDetail extends QCSessionSummary { plan: QCInspectionPlan; measurements: QCMeasurementRecord[] }
export interface IngestedFileRecord {
  sha256: string; original_filename: string; source_path: string; job_id: string | null
  status: 'PROCESSED' | 'DUPLICATE' | 'FAILED'; error_message: string | null; ingested_at: string
}
export interface WatchfolderStatus {
  enabled: boolean; running: boolean; inbox_dir: string
  incoming_count: number; processing_count: number; processed_count: number; failed_count: number
  recent_files: IngestedFileRecord[]
}
export interface WebhookConfig { id: string; name: string; url: string; secret: string; events: string[]; enabled: boolean }
export interface WebhookConfigFile { schema_version: string; webhooks: WebhookConfig[] }
export interface WebhookDeliveryRecord {
  id: string; webhook_id: string; event_type: string; payload: Record<string, unknown>
  status: 'PENDING' | 'DELIVERED' | 'FAILED'; attempts: number
  last_http_status: number | null; last_error: string | null; next_retry_at: string | null; created_at: string
}
export interface KioskJobItem {
  job_id: string; filename: string; part_name: string; part_number: string | null; revision: string | null
  material: string | null; customer: string | null; order_ref: string | null; status: string
  verified_at: number | null; current_version: number; updated_at: number
  nc_count: number; latest_nc_id: string | null; qc_status: string; qc_session_count: number
  artifacts: Record<string, string | Record<string, string>>
}

// ---- v3.5 3-Tier Hybrid CAM Engine -----------------------------------------------------------------
export type CAMBackendId = 'cycle_template' | 'freecad_headless' | 'fusion_bridge'
export interface CAMHealthStatus {
  backend: CAMBackendId; available: boolean; version: string | null; detail: string
  last_heartbeat_at: string | null; capabilities: Record<string, unknown>
}
export interface CAMConfig {
  schema_version: string; freecad_cmd: string; freecad_timeout_sec: number
  freecad_post_processors: Record<string, string>
  fusion_templates_dir: string; freecad_toolbits_dir: string; fusion_heartbeat_ttl_sec: number
}
export interface CAMRecommendation {
  recommended_backend: CAMBackendId; ideal_backend: CAMBackendId; fallback_applied: boolean
  strategy_preset: 'standard' | 'adaptive_rough_finish' | 'surface_3d'; reason: string
  available_backends: CAMBackendId[]
}
/** quoting_rates_v2.json: the material rate families the offer uses */
export interface MaterialRate {
  keywords: string[]
  density_kg_dm3: number
  raw_cost_eur_kg: number
  machinability_time_factor: number
}
export interface QuotingRates {
  currency: string
  materials: Record<string, MaterialRate>
}

/** v6.1 live view: what the Fusion add-in is doing right now */
export interface CamProgressOp {
  name: string
  strategy: string
  tool?: number
  d?: number
  tool_type?: string
  tool_name?: string
  tilted?: boolean
  state: 'wacht' | 'rekent' | 'klaar' | 'waarschuwing' | 'fout'
  msg?: string
}
export interface CamProgress {
  stage?: string
  stage_index?: number
  stages?: string[]
  message?: string
  elapsed_s?: number
  done?: number
  total?: number
  setups?: { name: string; ops: CamProgressOp[] }[]
  updated_at?: string
}

/** v6.1 / v6.3 the posted program as a playable 3-axis / 3+2 / 5-axis tool path (TNC-style graphics) */
export interface BackplotMove {
  l: number // block number
  o: number // index into ops
  t: number // tool number
  r: boolean // rapid (FMAX)
  f: string // modal feed ('FMAX' or mm/min)
  s: number // spindle speed
  p: [number, number, number][]
  ax?: [number, number, number]   // global unit tool-axis vector at move start (default [0,0,1])
  ax1?: [number, number, number]  // optional end tool-axis vector for simultaneous 5-axis TCPM
  pl?: [number, number, number]   // active PLANE SPATIAL [SPA, SPB, SPC] or TCPM [A, B, C] deg
  m5?: boolean                    // true on simultaneous 5-axis TCPM move
}
export interface BackplotVerifyFinding {
  x: number
  y: number
  z?: number
  max_mm: number
  op?: string
  plane?: string
  line?: number
}
export interface BackplotVerifySummary {
  status?: string
  engine?: string
  gouges: BackplotVerifyFinding[]
  fixture_collisions: BackplotVerifyFinding[]
  rapids_in_material: { line: number; op?: string; depth_mm?: number }[]
  max_gouge_mm?: number
  max_leftover_mm?: number
}
export interface Backplot {
  filename: string
  stock: { min: [number, number, number] | null; max: [number, number, number] | null }
  tools: Record<string, { d: number; kind: string; taper_deg: number; cr: number }>
  ops: string[]
  moves: BackplotMove[]
  blocks: string[]
  unsupported: string[]
  is_multiaxis?: boolean
  has_simultaneous_5ax?: boolean
  planes?: [number, number, number][]
  fixture_glb_url?: string | null
  verify?: BackplotVerifySummary | null
}

export interface CAMTaskRecord {
  task_id: string; job_id: string; setup_index: number; backend: CAMBackendId
  status: 'QUEUED' | 'RUNNING' | 'COMPLETED' | 'FAILED'
  machine_profile_id?: string; strategy_preset?: string; fusion_template_name?: string | null
  nc_filename: string | null; project_filename: string | null; estimated_cycle_sec: number | null
  tools_used: Record<string, unknown>[]; warnings: string[]; error_message: string | null
  created_by?: string; created_at?: string; completed_at?: string | null; started_at?: string | null
  nc_download_url?: string | null; project_download_url?: string | null
}

// ---- v4.0 STEP + PDF Dual-Input, B-Rep Matcher & 3D-DFM -------------------------------------------
export type PdfCalloutKind = 'hole_tolerance' | 'thread' | 'surface_roughness' | 'gdt' | 'linear_tolerance' | 'note'
export interface PdfCallout {
  callout_id: string
  kind: PdfCalloutKind
  raw_text: string
  count: number
  nominal_mm: number | null
  iso_fit: string | null
  plus_tol_mm: number | null
  minus_tol_mm: number | null
  thread_spec: string | null
  depth_mm: number | null
  through_all: boolean
  pcd_mm: number | null
  roughness_ra: number | null
  gdt_symbol: string | null
  gdt_value_mm: number | null
  datum_ref: string | null
  target_hint: string | null
  confidence: number
}
export interface PdfAnnotationSet {
  schema_version: string
  part_name: string | null
  part_number: string | null
  revision: string | null
  material: string | null
  general_tolerance: string
  units: 'mm' | 'inch'
  callouts: PdfCallout[]
  notes: string[]
}
export interface StepFaceSummary {
  face_index: number
  surface_type: 'plane' | 'cylinder' | 'cone' | 'torus' | 'bspline' | 'sphere' | 'other'
  area_mm2: number
  centroid: [number, number, number]
  normal: [number, number, number] | null
  axis: [number, number, number] | null
  diameter_mm: number | null
  is_internal: boolean | null
  z_min: number
  z_max: number
}
export interface StepCylinderGroup {
  group_id: string
  diameter_mm: number
  is_internal: boolean
  axis: [number, number, number]
  count: number
  face_indices: number[]
  centers: [number, number, number][]
  depth_mm: number | null
  is_bolt_circle: boolean
  pcd_mm: number | null
  pcd_center: [number, number, number] | null
}
export interface StepGeometryInventory {
  schema_version: string
  is_valid_solid: boolean
  solid_count: number
  bbox_min: [number, number, number]
  bbox_max: [number, number, number]
  volume_mm3: number
  surface_area_mm2: number
  rotational_surface_ratio: number
  rotational_hint: boolean
  faces: StepFaceSummary[]
  cylinder_groups: StepCylinderGroup[]
}
export type FaceBindingStatus = 'AUTO_MATCHED' | 'AMBIGUOUS' | 'UNMATCHED' | 'USER_CONFIRMED' | 'REJECTED'
export interface FaceAnnotationBinding {
  callout: PdfCallout
  status: FaceBindingStatus
  confidence: number
  bound_face_indices: number[]
  candidate_face_indices: number[]
  match_reason: string
  iso286?: {
    nominal_mm?: number
    fit_class?: string
    kind?: 'hole' | 'shaft'
    upper_dev_um: number
    lower_dev_um: number
    min_mm: number
    max_mm: number
  } | null
}
export interface DualInputBindingResult {
  job_id: string
  auto_matched_count: number
  ambiguous_count: number
  unmatched_count: number
  bindings: FaceAnnotationBinding[]
}
export type Dfm3DCategory = 'undercut' | 'thin_wall' | 'tool_reach' | 'internal_radius' | 'setup_count'
export interface Dfm3DFinding {
  finding_id: string
  category: Dfm3DCategory
  severity: 'INFO' | 'WARNING' | 'ERROR'
  message: string
  measured_value_mm: number | null
  limit_value_mm: number | null
  face_indices: number[]
  location_xyz: [number, number, number] | null
  suggestion: string | null
}
export interface Dfm3DReport {
  job_id: string
  material: string
  recommended_axes: string[]
  requires_5_axis: boolean
  rotational_hint: boolean
  error_count: number
  warning_count: number
  findings: Dfm3DFinding[]
}

// ---- v4.5 Turn-Mill & Rotational Geometry (PartSpec v3.0) -----------------------------------------
export type StockTypeV3 = 'block' | 'cylinder' | 'tube' | 'ring' | 'forging'
export interface StockSpecV3 {
  stock_type: StockTypeV3
  length_x?: number | null
  width_y?: number | null
  thickness_z?: number | null
  outer_diameter_mm?: number | null
  inner_diameter_mm?: number | null
  length_mm?: number | null
  forging_allowance_mm?: number
  confidence?: number
}
export interface ProfileVertex {
  r_mm: number
  z_mm: number
  segment_type?: 'line' | 'arc_cw' | 'arc_ccw'
  arc_radius_mm?: number | null
  edge_break_kind?: 'none' | 'chamfer' | 'fillet'
  edge_break_mm?: number
  iso_fit?: string | null
  roughness_ra?: number | null
  runout_tol_mm?: number | null
}
export interface RevolveProfile {
  od_vertices: ProfileVertex[]
  id_vertices: ProfileVertex[]
  datum_axis_ref?: string
  confidence?: number
}
export interface TurnGroove {
  id: string
  location: 'od' | 'id' | 'front_face' | 'back_face'
  z_start_mm: number
  width_mm: number
  depth_mm: number
  bottom_radius_mm?: number
  standard_ref?: string | null
}
export interface TurnThread {
  id: string
  location: 'od' | 'id'
  thread_spec: string
  nominal_diameter_mm: number
  pitch_mm: number
  z_start_mm: number
  z_end_mm: number
  thread_class?: string
  lead_out_chamfer_mm?: number
}
export interface PolarPatternFeature {
  feature_type: 'hole' | 'pocket_circle' | 'slot'
  diameter_mm: number
  depth_mm?: number | null
  through_all?: boolean
  thread_spec?: string | null
  iso_fit?: string | null
  counterbore_diameter_mm?: number | null
  counterbore_depth_mm?: number | null
  countersink_angle_deg?: number | null
  slot_length_mm?: number | null
}
export interface PolarPattern {
  id: string
  orientation: 'axial' | 'radial'
  face: 'front' | 'back' | 'od'
  count: number
  pcd_mm?: number | null
  z_mm?: number
  start_angle_deg?: number
  span_angle_deg?: number
  feature: PolarPatternFeature
  confidence?: number
}
export interface WrenchFlat {
  id: string
  kind: 'two_flats' | 'hex'
  across_flats_mm: number
  z_start_mm: number
  z_end_mm: number
  angle_offset_deg?: number
}
export interface PartSpecV3 {
  schema_version?: string
  part_name: string
  part_number?: string | null
  revision?: string
  units?: 'mm'
  material?: string
  general_tolerance?: string
  datum_origin?: string
  stock: StockSpecV3
  revolve_profile: RevolveProfile | null
  turn_grooves: TurnGroove[]
  turn_threads: TurnThread[]
  polar_patterns: PolarPattern[]
  wrench_flats: WrenchFlat[]
}
export interface ProfileValidationResult {
  is_valid: boolean
  errors: string[]
  warnings: string[]
  max_od_mm: number
  min_id_mm: number
  total_length_mm: number
  revolved_volume_mm3: number
  closed_rz_loop: [number, number][]
  requires_op1b_flip: boolean
  recommended_raw_stock_type: 'cylinder' | 'tube'
  recommended_raw_od_mm: number
  recommended_raw_id_mm: number
  recommended_saw_length_mm: number
}
export interface LatheToolSpec {
  station: string
  kind: string
  description: string
  nose_radius_mm: number
  min_bore_mm?: number | null
  width_mm?: number | null
  angle_deg?: number | null
}
export interface LatheProfile {
  id: string
  name: string
  dialect: 'iso_turning'
  file_extension: '.nc'
  has_live_tooling: boolean
  has_c_axis: boolean
  has_y_axis: boolean
  has_sub_spindle: boolean
  max_rpm: number
  chuck_max_rpm: number
  max_swing_mm: number
  max_turning_length_mm: number
  bar_feeder_max_od_mm: number
  default_chuck_grip_mm: number
  default_face_allowance_mm: number
  default_parting_blade_mm: number
}
export interface LatheProfileLibrary {
  schema_version: string
  profiles: LatheProfile[]
  default_lathe_tools: LatheToolSpec[]
}
export interface BarStockAdvice {
  stock_type: 'cylinder' | 'tube'
  raw_od_mm: number
  raw_id_mm: number
  saw_length_mm: number
  finished_length_mm: number
  face_allowance_mm: number
  chuck_grip_mm: number
  parting_blade_mm: number
  bar_feeder_compatible: boolean
  raw_mass_kg: number
  finished_mass_kg: number
}
export interface TurnMillOperationStep {
  op_code: string
  process: 'turning' | 'milling' | 'turn_mill'
  machine_type: string
  machine_profile_id: string
  workholding: string
  description: string
  operations: string[]
  feature_ids: string[]
  stock_allowance_mm: Record<string, number>
}
export interface TurnMillSetupPlan {
  route: 'pure_turning' | 'split_lathe_then_mill' | 'integrated_turn_mill'
  lathe_profile_id: string
  requires_op1b_flip: boolean
  requires_milling_ops: boolean
  bar_stock: BarStockAdvice
  steps: TurnMillOperationStep[]
  notes: string[]
}
export interface TurnMillCompileResponse {
  job_id: string
  is_valid: boolean
  solid_count: number
  volume_mm3: number
  measured_od_mm: number
  measured_length_mm: number
  colored_faces: Record<string, number>
  warnings: string[]
  validation: ProfileValidationResult
  setup_plan: TurnMillSetupPlan
  part_spec_v3: PartSpecV3
  qc_items_count: number
  has_op2_milling_spec: boolean
  step_url: string
  glb_url: string
}
export interface TurningNCResult {
  filename: string
  machine_profile_id: string
  machine_name: string
  dialect: string
  max_css_rpm: number
  raw_od_mm: number
  saw_length_mm: number
  total_length_mm: number
  code: string
  line_count: number
  warnings: string[]
  operations: string[]
  download_url: string | null
}
export interface TurnMillState {
  job_id: string
  part_spec_v3: PartSpecV3
  validation: ProfileValidationResult | null
  setup_plan: TurnMillSetupPlan | null
  has_op2_milling_spec: boolean
  nc_files: { filename: string; download_url: string }[]
}

// ---- v4.8 5-Axis Accessibility, Multi-Setup Fusion Handoff & Quoting v2 ---------------------------
export type MachineClassV2 = 'lathe_2ax' | 'mill_3ax' | 'mill_5ax' | 'turnmill_cy'
export type RecommendedMachineRoute =
  | '3_axis'
  | '3plus2_5axis'
  | '5axis_simultaneous'
  | 'lathe_plus_3axis'
  | 'lathe_plus_5axis'
export interface KinematicConfig {
  profile_id: string
  a_min_deg: number
  a_max_deg: number
  c_continuous: boolean
  angle_cluster_deg: number
  max_accessible_dot_angle_deg: number
}
export interface IndexedOrientation {
  orientation_id: string
  label: string
  approach_vector: [number, number, number]
  a_deg: number
  c_deg: number
  spa_deg: number
  spb_deg: number
  spc_deg: number
  within_machine_limits: boolean
  requires_reclamp_setup: boolean
  covered_face_indices: number[]
  covered_area_mm2: number
}
export interface AccessibilityReport {
  job_id: string
  kinematic_profile_id: string
  recommended_route: RecommendedMachineRoute
  setup_count_3ax: number
  setup_count_5ax: number
  requires_5ax_simultaneous: boolean
  rotational_hint: boolean
  orientations: IndexedOrientation[]
  simultaneous_5ax_face_indices: number[]
  unreachable_face_indices: number[]
  notes: string[]
}
export interface LinkedSetupSpec {
  setup_index: number
  name: string
  process: 'turning' | 'milling_3ax' | 'milling_3plus2' | 'milling_5ax'
  machine_class: MachineClassV2
  stock_from_preceding_setup: boolean
  fixture_artifact: string | null
  fusion_template_name: string | null
  indexed_orientations: IndexedOrientation[]
  estimated_tool_count: number
  stock_removal_share: number
  complexity_mode: 'prismatic_2_5d' | 'indexed_3plus2' | 'simultaneous_5ax'
}
export interface MultiSetupPlan {
  job_id: string
  part_name: string
  material: string
  setups: LinkedSetupSpec[]
  requires_cam_human_review: boolean
  review_reasons: string[]
}
export interface HolderCollisionFinding {
  setup_index: number
  operation_name: string
  severity: 'WARNING' | 'ERROR'
  kind: 'holder_collision' | 'shaft_rub' | 'excessive_stickout' | 'toolpath_error'
  tool_number: number | null
  tool_diameter_mm: number | null
  stickout_mm: number | null
  ld_ratio: number | null
  message: string
}
export interface HandoffChecklistItem {
  item_id: string
  severity: 'INFO' | 'WARNING' | 'ERROR'
  category: 'fixture' | 'collision' | 'simultaneous_5ax' | 'thin_wall' | 'simulation'
  description: string
  checked: boolean
}
export interface MultiSetupHandoffStatus {
  handoff_id?: string
  id?: string
  job_id: string
  cam_task_id?: string | null
  status: 'PLANNED' | 'RUNNING' | 'READY_FOR_CAM_REVIEW' | 'APPROVED' | 'FAILED'
  can_auto_release_nc: boolean
  f3d_filename: string | null
  f3d_download_url?: string | null
  collisions: HolderCollisionFinding[]
  checklist: HandoffChecklistItem[]
  setup_cycle_times?: Record<string, number>
  approved_by: string | null
  approved_at: string | null
}
export interface MultiSetupState {
  job_id: string
  plan: MultiSetupPlan | null
  latest_handoff: MultiSetupHandoffStatus | null
  handoffs: MultiSetupHandoffStatus[]
}
export interface SetupCostLine {
  setup_index: number
  name: string
  machine_class: MachineClassV2
  hourly_rate_eur: number
  setup_minutes: number
  programming_minutes: number
  cycle_minutes_per_part: number
  cycle_time_source: 'mrr_estimated' | 'cam_verified'
  one_time_cost_eur: number
  recurring_cost_per_part_eur: number
}
export interface QuantityBreakPrice {
  quantity: number
  unit_price_eur: number
  total_price_eur: number
  lead_hours_total: number
}
export interface SecondaryProcessCostLine {
  id: string
  process: string
  label: string
  target: string
  one_time_cost_eur: number
  recurring_cost_per_part_eur: number
  lead_hours: number
  note: string
}
export interface MultiMachineQuoteResult {
  job_id: string
  material: string
  matched_material_key: string
  source: 'mrr_estimated' | 'cam_verified'
  currency: string
  raw_weight_kg: number
  finished_weight_kg: number
  chip_weight_kg: number
  material_cost_per_part_eur: number
  qc_cost_per_part_eur: number
  total_one_time_setup_prog_eur: number
  total_cycle_minutes_per_part: number
  secondary_process_cost_per_part_eur?: number
  setup_lines: SetupCostLine[]
  secondary_processes?: SecondaryProcessCostLine[]
  quantity_breaks: QuantityBreakPrice[]
}

// ---- v5.0 Parametric 3D Product Families & Local FEM Pre-Check -------------------------------------
export type FamilyId = 'precision_flange_hub' | 'monoblock_wheel' | 'open_impeller' | 'involute_gear_spline'

export interface FemEngineStatus {
  gmsh_available: boolean
  gmsh_mode: 'python' | 'cli' | null
  gmsh_path: string | null
  ccx_available: boolean
  ccx_path: string | null
  calculix_ready: boolean
  active_method: 'calculix_fem' | 'analytical_precheck'
}

export interface FamilyMetadata {
  family_id: FamilyId
  display_name: string
  description: string
  is_dynamic_safety_part: boolean
  json_schema: Record<string, unknown>
  default_params: Record<string, unknown>
}

export interface EtrtoBoltPreset {
  lug_count: number
  pcd_mm: number
  centerbore_mm: number
  lug_seat: 'cone_60' | 'ball_r13' | 'ball_r14' | 'flat'
}

export interface FamiliesCatalogResponse {
  families: FamilyMetadata[]
  etrto_profiles: {
    supported_diameters_inch: number[]
    supported_widths_j: number[]
    common_bolt_presets: Record<string, EtrtoBoltPreset>
    fem_materials: Record<string, { youngs_modulus_mpa: number; poisson_nu: number; yield_rp02_mpa: number; density_kg_m3: number }>
  }
  fem_engines: FemEngineStatus
  fem_disclaimer: string
}

export interface InvariantViolation {
  code: string
  severity: 'WARNING' | 'ERROR'
  field: string
  message: string
  suggested_fix?: string | null
}

export interface InvariantCheckResult {
  family_id: FamilyId
  is_valid: boolean
  violations: InvariantViolation[]
  derived_dimensions: Record<string, number>
}

export interface FamilyIntakeResult {
  family_id: FamilyId
  extracted_params: Record<string, unknown>
  missing_params: string[]
  applied_defaults: Record<string, unknown>
  confidence: number
  notes: string[]
}

export interface FemLoadCase {
  name: string
  description: string
  applied_force_n?: number | null
  rotational_rpm?: number | null
  dynamic_load_factor: number
}

export interface FemPrecheckReport {
  job_id: string
  family_id?: FamilyId | null
  method: 'calculix_fem' | 'analytical_precheck'
  material: string
  load_case: FemLoadCase
  max_von_mises_mpa: number
  yield_strength_mpa: number
  min_safety_factor: number
  required_safety_factor: number
  max_displacement_mm: number
  verdict: 'PASS' | 'WARN' | 'FAIL'
  stress_glb_filename?: string | null
  recommendations: string[]
  disclaimer: string
}

export interface FamilyValidateResponse {
  invariants: InvariantCheckResult
  analytical_preview: FemPrecheckReport
}

export interface FamilyBuildResult {
  build_id: string
  job_id: string
  family_id: FamilyId
  step_filename: string
  glb_filename?: string | null
  volume_mm3: number
  bbox_mm: [number, number, number]
  recommended_route: string
  warnings: string[]
}

export interface FamilyBuildResponse {
  build: FamilyBuildResult
  job_id: string
  invariants: InvariantCheckResult
  qc_items_count: number
  multi_setup?: {
    handoff_id: string
    route: string
    setup_count: number
    requires_cam_human_review: boolean
  } | null
  quote_v2?: {
    unit_price_qty1_eur: number
    total_cycle_minutes: number
    source: string
  } | null
  fem_precheck: FemPrecheckReport
  step_url: string
  glb_url: string
}

export interface FemPrecheckResponse {
  report: FemPrecheckReport
  stress_glb_url: string | null
  fem_engines: FemEngineStatus
}

// ---- v5.5 Standardized 7-Step CAM SOP Engine -------------------------------------------------------
export interface SOPRecipe {
  schema_version: string
  sop_id: string
  name: string
  material_group: 'aluminum' | 'steel' | 'stainless' | 'plastic'
  description: string
  default_clamp_bite_mm: number
  steps: Record<string, Record<string, unknown>>
}

export interface SOPOperation {
  op_index: number
  sop_step: number
  sub_phase: string
  op_name: string
  feature_ids: string[]
  tool_number: number
  tool_id: string
  tool_type: string
  tool_diameter_mm: number
  is_placeholder_tool: boolean
  rpm: number
  feed_mm_min: number
  plunge_feed_mm_min: number
  z_top_mm: number
  z_bottom_mm: number
  stepdown_mm: number
  radial_stock_mm: number
  axial_stock_mm: number
  params: Record<string, unknown>
}

export interface SOPExecutionPlan {
  job_id: string
  part_name: string
  material: string
  sop_id: string
  setup_index: number
  clamp_bite_mm: number
  max_safe_perimeter_z_mm: number
  operations: SOPOperation[]
  warnings: string[]
  skipped_steps: string[]
}

export interface SOPPreviewResponse {
  plan: SOPExecutionPlan
  recipe: SOPRecipe
  machine_profile_id: string
  dialect: string
  freecad_op_count: number
  fusion_op_count: number
}

export interface SOPRunResponse {
  sop_run_id: string
  cam_task_id: string
  cam_result: CAMTaskRecord
  execution_plan: SOPExecutionPlan
  warnings: string[]
  nc_download_url: string | null
  project_download_url: string | null
}

export interface SOPRunHistoryItem {
  id: string
  job_id: string
  cam_task_id: string | null
  sop_id: string
  backend: 'freecad_headless' | 'fusion_bridge'
  setup_index: number
  clamp_bite_mm: number
  status: string
  nc_filename: string | null
  project_filename: string | null
  estimated_cycle_sec: number | null
  error_message: string | null
  nc_download_url: string | null
  project_download_url: string | null
  warnings: string[]
  created_by: string
  created_at: string
  completed_at?: string | null
}

// ---- Additive / 3D Printing (Vendor-Agnostic FDM) --------------------------------------------------
export type MeshResolution = 'draft' | 'standard' | 'fine'
export type SupportMode = 'none' | 'buildplate' | 'everywhere'
export type PrinterNetworkProtocol = 'none' | 'moonraker' | 'octoprint' | 'prusalink' | 'bambu_lan'
export type SlicerTier = 'estimator' | 'orcaslicer_cli' | 'prusaslicer_cli' | 'cura_cli'
export type PrinterState = 'offline' | 'idle' | 'printing' | 'paused' | 'finished' | 'error' | 'unconfigured'
export type PrinterControlAction = 'pause' | 'resume' | 'cancel'
export type PrintQueueStatus = 'queued' | 'waiting_bed_clear' | 'printing' | 'completed' | 'failed' | 'cancelled'

export interface PrinterProfile {
  id: string
  name: string
  manufacturer: string
  kinematics: 'corexy' | 'bedslinger' | 'delta' | 'other'
  bed_x_mm: number
  bed_y_mm: number
  bed_z_mm: number
  nozzle_mm: number
  supported_nozzles_mm: number[]
  enclosed: boolean
  input_shaper: boolean
  max_nozzle_c: number
  max_bed_c: number
  hourly_rate_eur: number
  speed_factor: number
  setup_minutes: number
  slicer_profile: string
  gcode_flavor: 'gcode' | 'bgcode'
  network_protocol: PrinterNetworkProtocol
  network_url: string
  network_api_key_env: string
  bambu_serial?: string
  camera_url?: string
  web_ui_url?: string
  prusaslicer_profile?: string
  prusalink_url?: string
  prusalink_api_key_env?: string
}

export interface PrinterLibrary {
  schema_version: string
  profiles: PrinterProfile[]
}

export interface FilamentProfile {
  id: string
  name: string
  polymer: string
  density_g_cm3: number
  cost_eur_kg: number
  nozzle_temp_c: number
  bed_temp_c: number
  requires_enclosure: boolean
  shrinkage_pct: number
  max_overhang_deg: number
  note: string
}

export interface FilamentLibrary {
  schema_version: string
  filaments: FilamentProfile[]
}

export interface PrintSettings {
  printer_id: string
  filament_id: string
  nozzle_mm: number
  layer_height_mm: number
  perimeters: number
  infill_pct: number
  supports: SupportMode
  brim_mm: number
  resolution: MeshResolution
  rotation_xyz_deg: [number, number, number]
}

export interface PrintDfmIssue {
  severity: 'error' | 'warning' | 'info'
  code: string
  title: string
  detail: string
  metric_value: number | null
  recommendation: string
}

export interface OrientationCandidate {
  id: string
  label: string
  rotation_xyz_deg: [number, number, number]
  bbox_mm: [number, number, number]
  bed_contact_cm2: number
  overhang_area_cm2: number
  overhang_pct: number
  height_mm: number
  fits_bed: boolean
  score: number
}

export interface MeshStats {
  triangles: number
  vertices: number
  watertight: boolean
  is_volume: boolean
  volume_cm3: number
  surface_area_cm2: number
  bbox_mm: [number, number, number]
  open_boundary_edges: number
}

export interface PrintAnalysisReport {
  job_id: string
  printer_id: string
  filament_id: string
  rotation_xyz_deg: [number, number, number]
  mesh: MeshStats
  fits_bed: boolean
  bed_contact_cm2: number
  overhang_area_cm2: number
  overhang_pct: number
  overhang_threshold_deg: number
  min_wall_mm_est: number | null
  recommended_supports: SupportMode
  recommended_brim_mm: number
  passed: boolean
  errors: number
  warnings: number
  issues: PrintDfmIssue[]
  orientations: OrientationCandidate[]
  overhang_glb_url: string | null
}

export interface PrintExportResponse {
  job_id: string
  resolution: MeshResolution
  rotation_xyz_deg: [number, number, number]
  triangles: number
  stl_url: string
  threemf_url: string
  stl_bytes: number
  threemf_bytes: number
}

export interface PrintSliceResult {
  run_id: string
  job_id: string
  printer_id: string
  filament_id: string
  tier: SlicerTier
  status: 'COMPLETED' | 'FAILED'
  estimated_time_min: number
  part_grams: number
  support_grams: number
  total_grams: number
  filament_meters: number
  estimated_cost_eur: number
  layer_count: number
  output_files: Record<string, string>
  warnings: string[]
  settings: Record<string, unknown>
  created_at: string
}

export interface PrintRunRecord {
  id: string
  job_id: string
  printer_id: string
  filament_id: string
  tier: SlicerTier
  status: string
  settings: Record<string, unknown>
  estimated_time_min: number
  estimated_grams: number
  estimated_cost_eur: number
  output_files: Record<string, string>
  warnings: string[]
  created_by: string
  created_at: string
}

export interface PrintQuantityBreak {
  quantity: number
  parts_per_plate: number
  plates_needed: number
  unit_cost_eur: number
  total_cost_eur: number
  total_time_min: number
}

export interface CncComparisonSummary {
  available: boolean
  cnc_machine_label: string | null
  cnc_material: string | null
  cnc_unit_cost_qty1_eur: number | null
  cnc_unit_cost_qty10_eur: number | null
  savings_qty1_eur: number | null
  note: string
}

export interface PrintQuoteResult {
  job_id: string
  printer_id: string
  printer_name: string
  filament_id: string
  filament_name: string
  tier: SlicerTier
  estimated_time_min: number
  total_grams: number
  material_cost_eur: number
  machine_cost_eur: number
  setup_post_cost_eur: number
  overhead_cost_eur: number
  unit_cost_qty1_eur: number
  parts_per_plate: number
  quantity_breaks: PrintQuantityBreak[]
  cnc_comparison: CncComparisonSummary | null
}

export interface PrintHealth {
  estimator: { backend: string; available: boolean; version: string; detail: string }
  cli_slicer: {
    backend: string
    available: boolean
    version: string | null
    detail: string
    executable: string | null
    slicers?: Record<string, { backend: string; available: boolean; version: string | null; executable: string | null }>
  }
  prusaslicer_cli: { backend: string; available: boolean; version: string | null; detail: string; executable: string | null }
}

export interface PrinterSendResponse {
  ok: boolean
  protocol: PrinterNetworkProtocol
  printer_id: string
  printer_name: string
  remote_filename: string
  started_print: boolean
  detail: string
}

export type PrusaLinkSendResponse = PrinterSendResponse

export interface PrinterLiveStatus {
  printer_id: string
  printer_name: string
  manufacturer: string
  protocol: PrinterNetworkProtocol
  online: boolean
  state: PrinterState
  nozzle_temp_c: number | null
  nozzle_target_c: number | null
  bed_temp_c: number | null
  bed_target_c: number | null
  chamber_temp_c: number | null
  progress_pct: number | null
  current_file: string | null
  elapsed_sec: number | null
  remaining_sec: number | null
  layer_current: number | null
  layer_total: number | null
  bed_clear: boolean
  camera_available: boolean
  camera_snapshot_url: string | null
  web_ui_url: string | null
  error: string | null
  checked_at: string
}

export interface FleetStatusResponse {
  printers: PrinterLiveStatus[]
  summary: Record<string, number>
  checked_at: string
}

export interface PrinterControlResponse {
  ok: boolean
  printer_id: string
  protocol: PrinterNetworkProtocol
  action: PrinterControlAction
  detail: string
}

export interface PrinterMatchCandidate {
  printer_id: string
  printer_name: string
  compatible: boolean
  ready_now: boolean
  bed_clear: boolean
  state: PrinterState
  reasons: string[]
}

export interface PrintQueueItemView {
  id: string
  job_id: string
  job_filename: string
  printer_id: string
  assigned_printer_id: string | null
  filament_id: string
  copies: number
  copies_completed: number
  priority: number
  status: PrintQueueStatus
  settings: Record<string, unknown>
  notes: string
  last_error: string | null
  created_by: string
  created_at: string
  updated_at: string
  compatible_printers: PrinterMatchCandidate[]
  has_gcode: boolean
  has_threemf: boolean
}

// ---- v6.5 Closed-Loop Shopfloor Calibration ---------------------------------------------------------
export interface CycleTimeLogCreate {
  job_id: string
  cam_task_id?: string | null
  setup_index?: number
  machine_class: 'lathe_2ax' | 'mill_3ax' | 'mill_5ax' | 'turnmill_cy'
  material_group: 'aluminum' | 'steel' | 'stainless' | 'plastic' | 'brass_copper'
  estimated_cycle_sec: number
  actual_cycle_sec: number
  actual_setup_min?: number | null
  notes?: string
}

export interface CycleTimeLogRecord {
  id: string
  job_id: string
  job_filename: string | null
  cam_task_id: string | null
  setup_index: number
  machine_class: string
  material_group: string
  estimated_cycle_sec: number
  actual_cycle_sec: number
  actual_setup_min: number | null
  ratio: number
  error_pct: number
  operator: string
  notes: string
  recorded_at: string
}

export interface CycleGroupStat {
  machine_class: string
  material_group: string
  sample_count: number
  mean_ratio: number
  median_ratio: number
  mean_error_pct: number
  avg_estimated_min: number
  avg_actual_min: number
  avg_setup_min: number | null
}

export interface QCDriftStat {
  material_group: string
  feature_category: 'hole_fit' | 'pocket_wall' | 'outer_contour' | 'depth_z'
  label: string
  sample_count: number
  mean_bias_um: number
  std_um: number
  cpk: number | null
  pass_rate: number
}

export interface CalibrationProposal {
  proposal_id: string
  category: 'quoting_buffer' | 'quoting_machinability' | 'quoting_setup' | 'sop_finish' | 'sop_ream'
  severity: 'info' | 'recommended' | 'high'
  title: string
  target_kind: 'quoting_v2' | 'sop_recipe'
  target_id: string
  parameter_path: string
  current_value: unknown
  proposed_value: unknown
  unit: string
  sample_count: number
  rationale: string
}

export interface CalibrationApplyRequest {
  proposal_id: string
  target_kind: 'quoting_v2' | 'sop_recipe'
  target_id: string
  parameter_path: string
  new_value: unknown
  sample_count: number
  rationale: string
}

export interface CalibrationAuditRecord {
  id: string
  proposal_id: string
  target_kind: string
  target_id: string
  parameter_path: string
  old_value: unknown
  new_value: unknown
  sample_count: number
  rationale: string
  applied_by: string
  applied_at: string
}

export interface CalibrationDashboard {
  summary: {
    days: number
    cycle_log_count: number
    overall_cycle_error_pct: number | null
    current_shopfloor_buffer: number
    qc_measurement_count: number
    overall_qc_pass_rate: number | null
    proposal_count: number
    applied_count: number
  }
  cycle_stats: CycleGroupStat[]
  qc_drift: QCDriftStat[]
  proposals: CalibrationProposal[]
  recent_cycle_logs: CycleTimeLogRecord[]
  audit_log: CalibrationAuditRecord[]
}
