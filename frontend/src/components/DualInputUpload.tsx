import { useRef, useState } from 'react'
import { api, formatBytes } from '../api/client'
import type { JobDetail } from '../types/partSpec'

interface UploadProps {
  onUploaded: (jobId: string) => void
}

/** v4.0 combined STEP + PDF uploader: STEP = geometry truth, PDF = annotations only. */
export default function DualInputUpload({ onUploaded }: UploadProps) {
  const stepInput = useRef<HTMLInputElement>(null)
  const pdfInput = useRef<HTMLInputElement>(null)
  const [stepFile, setStepFile] = useState<File | null>(null)
  const [pdfFile, setPdfFile] = useState<File | null>(null)
  const [material, setMaterial] = useState<string>('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function submit() {
    if (!stepFile || !pdfFile) return
    setError(null)
    setBusy(true)
    try {
      const res = await api.uploadDualInput(stepFile, pdfFile, material || undefined)
      setStepFile(null)
      setPdfFile(null)
      if (stepInput.current) stepInput.current.value = ''
      if (pdfInput.current) pdfInput.current.value = ''
      onUploaded(res.job_id)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="rounded-lg border border-indigo-800/70 bg-indigo-950/20 p-2.5 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold uppercase tracking-wide text-indigo-200">
          Dual-Input (.STEP + .PDF)
        </span>
        <span className="rounded border border-indigo-700/70 bg-indigo-500/15 px-1.5 py-0.5 text-[10px] font-medium text-indigo-200">
          v4.0
        </span>
      </div>
      <p className="text-[11px] leading-snug text-slate-400">
        3D-geometrie komt uit de <span className="text-slate-200">.STEP</span>; de{' '}
        <span className="text-slate-200">.PDF</span> levert alleen toleranties, schroefdraad en ruwheid.
      </p>

      <div className="grid grid-cols-2 gap-1.5">
        <button
          type="button"
          className={`btn justify-start truncate text-left ${stepFile ? 'border-emerald-700 text-emerald-200' : ''}`}
          disabled={busy}
          onClick={() => stepInput.current?.click()}
          title={stepFile ? `${stepFile.name} (${formatBytes(stepFile.size)})` : 'Kies klant-.step of .stp'}
        >
          <span className="truncate">{stepFile ? `✓ ${stepFile.name}` : '1. Kies .STEP'}</span>
        </button>
        <button
          type="button"
          className={`btn justify-start truncate text-left ${pdfFile ? 'border-emerald-700 text-emerald-200' : ''}`}
          disabled={busy}
          onClick={() => pdfInput.current?.click()}
          title={pdfFile ? `${pdfFile.name} (${formatBytes(pdfFile.size)})` : 'Kies bijbehorende 2D-tekening .pdf'}
        >
          <span className="truncate">{pdfFile ? `✓ ${pdfFile.name}` : '2. Kies .PDF'}</span>
        </button>
        <input
          ref={stepInput}
          type="file"
          accept=".step,.stp"
          className="hidden"
          onChange={(e) => setStepFile(e.target.files?.[0] ?? null)}
        />
        <input
          ref={pdfInput}
          type="file"
          accept="application/pdf,.pdf"
          className="hidden"
          onChange={(e) => setPdfFile(e.target.files?.[0] ?? null)}
        />
      </div>

      <div className="flex gap-1.5">
        <input
          type="text"
          className="txt-input flex-1"
          placeholder="Materiaal (optioneel, bv. Aluminum)"
          value={material}
          disabled={busy}
          onChange={(e) => setMaterial(e.target.value)}
        />
        <button
          type="button"
          className="btn btn-primary shrink-0"
          disabled={busy || !stepFile || !pdfFile}
          onClick={() => void submit()}
        >
          {busy ? 'Analyseren…' : 'Start'}
        </button>
      </div>

      {error && <div className="text-[11px] text-rose-400">{error}</div>}
    </section>
  )
}

interface BannerProps {
  job: JobDetail
  onReload: () => void
}

/** v4.0 Complexity Gatekeeper banner shown on BLOCK_REQUIRES_STEP (`awaiting_step`) or WARN_COMPLEX. */
export function ComplexityGatekeeperBanner({ job, onReload }: BannerProps) {
  const stepInput = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState<'step' | 'force' | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const report = job.complexity_report ?? null
  const isBlocked = job.status === 'awaiting_step'
  const isWarn = report?.verdict === 'WARN_COMPLEX'
  if (job.input_mode === 'dual_input' || (!isBlocked && !isWarn)) return null

  async function onAttachStep(files: FileList | null) {
    const file = files?.[0]
    if (!file) return
    setErr(null)
    setBusy('step')
    try {
      await api.attachStep(job.job_id, file)
      onReload()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
      if (stepInput.current) stepInput.current.value = ''
    }
  }

  async function onForce25D() {
    setErr(null)
    setBusy('force')
    try {
      await api.force25D(job.job_id)
      onReload()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  return (
    <section
      className={`rounded-lg border p-3 space-y-2 ${
        isBlocked
          ? 'border-amber-600/80 bg-amber-950/35 text-amber-100'
          : 'border-sky-800/70 bg-sky-950/25 text-slate-200'
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold">
              {isBlocked
                ? 'Complexity Gatekeeper: .STEP vereist (automatische 2D→3D reconstructie gepauzeerd)'
                : 'Complexity Gatekeeper: complexe 2D-tekening gedetecteerd'}
            </span>
            {report && (
              <span className="rounded border border-amber-500/50 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[11px]">
                score {Math.round(report.score * 100)}% · splines {Math.round(report.spline_ratio * 100)}%
              </span>
            )}
          </div>
          {report?.reasons && report.reasons.length > 0 && (
            <ul className="list-disc pl-5 text-xs text-slate-300 space-y-0.5">
              {report.reasons.map((r, i) => (
                <li key={i}>{r}</li>
              ))}
            </ul>
          )}
          {report?.recommended_action && (
            <p className="text-xs text-amber-200/90">{report.recommended_action}</p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <input
            ref={stepInput}
            type="file"
            accept=".step,.stp"
            className="hidden"
            onChange={(e) => void onAttachStep(e.target.files)}
          />
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy !== null}
            onClick={() => stepInput.current?.click()}
          >
            {busy === 'step' ? 'Koppelen…' : 'Voeg .STEP toe (Dual-Input)'}
          </button>
          {isBlocked && (
            <button
              type="button"
              className="btn border-amber-700 text-amber-200 hover:bg-amber-900/40"
              disabled={busy !== null}
              onClick={() => void onForce25D()}
            >
              {busy === 'force' ? 'Hervatten…' : 'Toch forceren als 2.5D'}
            </button>
          )}
        </div>
      </div>

      {err && <div className="text-xs text-rose-300">{err}</div>}
    </section>
  )
}
