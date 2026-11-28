import { useEffect, useState } from 'react'
import {
  api,
  ApiError,
  type MachineProfile,
  type NCArtifactSummary,
  type NCProgramResult,
} from '../api/client'

function highlightNcLine(line: string, dialect: string): { cls: string; text: string } {
  const trimmed = line.trim()
  if (dialect === 'heidenhain_klartext') {
    if (/^\d+\s*;/.test(trimmed) || trimmed.startsWith(';')) return { cls: 'text-slate-400 italic', text: line }
    if (/\b(BEGIN PGM|END PGM|BLK FORM)\b/.test(line)) return { cls: 'text-sky-300 font-semibold', text: line }
    if (/\b(TOOL CALL|PLANE SPATIAL|PLANE RESET)\b/.test(line)) return { cls: 'text-amber-300 font-semibold', text: line }
    if (/\b(CYCL DEF|CYCL CALL|CALL LBL|LBL)\b/.test(line)) return { cls: 'text-emerald-300 font-semibold', text: line }
    if (/^\s+Q\d+=/.test(line)) return { cls: 'text-cyan-200', text: line }
    return { cls: 'text-slate-100', text: line }
  }
  if (trimmed.startsWith('(') || trimmed.startsWith('%')) return { cls: 'text-slate-400 italic', text: line }
  if (/\b(T\d+\s+M06|G54|G55|G56|G43)\b/.test(line)) return { cls: 'text-amber-300 font-semibold', text: line }
  if (/\b(G81|G83|G84|G80|M29|M30)\b/.test(line)) return { cls: 'text-emerald-300 font-semibold', text: line }
  return { cls: 'text-slate-100', text: line }
}

/** v3.0 Agent 20: deterministic Heidenhain/ISO NC skeleton generator & syntax-highlighted viewer. */
export default function NcSkeletonPanel({
  jobId,
  version,
  kiosk = false,
}: {
  jobId: string
  version?: number
  kiosk?: boolean
}) {
  const [profiles, setProfiles] = useState<MachineProfile[]>([])
  const [profileId, setProfileId] = useState<string>('')
  const [setupIndex, setSetupIndex] = useState<number>(1)
  const [allowPlaceholder, setAllowPlaceholder] = useState<boolean>(false)
  const [result, setResult] = useState<NCProgramResult | null>(null)
  const [history, setHistory] = useState<NCArtifactSummary[]>([])
  const [busy, setBusy] = useState<boolean>(false)
  const [copied, setCopied] = useState<boolean>(false)
  const [errors, setErrors] = useState<string[]>([])

  useEffect(() => {
    api.getMachines().then((lib) => {
      setProfiles(lib.profiles)
      if (lib.profiles.length) {
        setProfileId((cur) => cur || lib.profiles[0].id)
      }
    }).catch((e: Error) => setErrors([`Machineprofielen laden mislukt: ${e.message}`]))
  }, [])

  useEffect(() => {
    setResult(null)
    setErrors([])
    api.listJobNc(jobId).then(setHistory).catch(() => setHistory([]))
  }, [jobId, version])

  const onGenerate = async () => {
    if (!profileId) return
    setBusy(true)
    setErrors([])
    try {
      const res = await api.generateNc(jobId, {
        setup_index: setupIndex,
        machine_profile_id: profileId,
        allow_placeholder_tools: allowPlaceholder,
        version,
      })
      setResult(res)
      api.listJobNc(jobId).then(setHistory).catch(() => undefined)
    } catch (e) {
      if (e instanceof ApiError && e.detail && typeof e.detail === 'object' && 'errors' in e.detail) {
        const errs = (e.detail as { errors?: string[] }).errors ?? [e.message]
        setErrors(errs)
      } else {
        setErrors([e instanceof Error ? e.message : String(e)])
      }
    } finally {
      setBusy(false)
    }
  }

  const onCopy = async () => {
    if (!result) return
    try {
      await navigator.clipboard.writeText(result.code)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      /* clipboard blocked */
    }
  }

  const btnCls = kiosk ? 'btn min-h-[48px] px-4 text-base font-semibold' : 'btn'

  return (
    <section className="panel space-y-3 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className={kiosk ? 'text-lg font-bold text-slate-100' : 'text-sm font-semibold text-slate-100'}>
            NC-Skelet Generator (Deterministisch)
          </h3>
          <p className="text-xs text-slate-400">
            Heidenhain TNC Klartext (.h) &amp; ISO G-code (.nc) — nul AI, 100% deterministische cycli.
          </p>
        </div>
        {result && (
          <div className="flex flex-wrap gap-2">
            <button className={btnCls} onClick={() => void onCopy()}>
              {copied ? 'Gekopieerd!' : 'Kopieer code'}
            </button>
            <a className={`${btnCls} btn-primary`} href={result.download_url} download={result.filename}>
              Download {result.filename}
            </a>
          </div>
        )}
      </div>

      {/* Mandatory simulator safety banner */}
      <div className="rounded-md border-2 border-amber-500/80 bg-rose-950/50 px-3 py-2.5 text-xs text-amber-100">
        <div className="font-bold uppercase tracking-wide text-rose-300">
          ⚠ Veiligheidswaarschuwing — Draft Simulator Skelet
        </div>
        <p className="mt-0.5 text-amber-100/95">
          NOOIT blind op de spil starten! Simuleer dit skelet altijd eerst in de Heidenhain TNC-simulator of
          CAM-verifier en controleer nulpunt (Preset/G54), gereedschapslengtes, spanklemmen en botsingen.
        </p>
      </div>

      {/* Controls */}
      <div className="flex flex-wrap items-end gap-2">
        <label className="min-w-[220px] flex-1">
          <span className="field-label">Machineprofiel</span>
          <select
            className={`sel-input w-full ${kiosk ? 'min-h-[48px] text-base' : ''}`}
            value={profileId}
            onChange={(e) => setProfileId(e.target.value)}
          >
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} ({p.file_extension} · {p.axes}-as)
              </option>
            ))}
          </select>
        </label>
        <label className="w-28">
          <span className="field-label">Opspanning</span>
          <select
            className={`sel-input w-full ${kiosk ? 'min-h-[48px] text-base' : ''}`}
            value={setupIndex}
            onChange={(e) => setSetupIndex(Number(e.target.value))}
          >
            <option value={1}>Op 1</option>
            <option value={2}>Op 2</option>
            <option value={3}>Op 3</option>
          </select>
        </label>
        <label className="flex cursor-pointer items-center gap-2 rounded border border-slate-700 bg-slate-900/70 px-3 py-2 text-xs text-slate-200">
          <input
            type="checkbox"
            checked={allowPlaceholder}
            onChange={(e) => setAllowPlaceholder(e.target.checked)}
          />
          <span>Sta placeholder T99 toe bij ontbrekend gereedschap</span>
        </label>
        <button className={`${btnCls} btn-primary`} disabled={busy || !profileId} onClick={() => void onGenerate()}>
          {busy ? 'Genereren…' : 'Genereer NC-skelet'}
        </button>
      </div>

      {/* Safety errors (HTTP 422) */}
      {errors.length > 0 && (
        <div className="rounded-md border border-rose-700 bg-rose-950/60 p-3 text-xs text-rose-200">
          <div className="font-semibold text-rose-300">NC-export geblokkeerd door veiligheidscontrole (HTTP 422):</div>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {errors.map((err, i) => (
              <li key={i}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Result warnings & tools */}
      {result && (
        <>
          {result.warnings.length > 0 && (
            <div className="rounded-md border border-amber-700/80 bg-amber-950/40 p-2.5 text-xs text-amber-200">
              <div className="font-semibold">Waarschuwingen ({result.warnings.length}):</div>
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {result.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          {result.used_tools.length > 0 && (
            <div className="flex flex-wrap gap-1.5 text-[11px]">
              {result.used_tools.map((t) => (
                <span
                  key={`${t.tool_id}-${t.description}`}
                  className={`rounded border px-2 py-0.5 font-mono ${
                    t.is_placeholder
                      ? 'border-amber-600 bg-amber-500/15 text-amber-200'
                      : 'border-slate-700 bg-slate-900 text-slate-200'
                  }`}
                >
                  T{t.tool_number} Ø{t.diameter_mm} · S{t.rpm} F{t.feed_mm_min} · {t.description}
                </span>
              ))}
            </div>
          )}

          {/* Syntax-highlighted NC code viewer */}
          <div className="overflow-hidden rounded-md border border-slate-700 bg-slate-950">
            <div className="flex items-center justify-between border-b border-slate-800 px-3 py-1.5 text-[11px] text-slate-400">
              <span className="font-mono text-slate-200">{result.filename}</span>
              <span>
                {result.line_count} regels · {result.operations_count} bewerkingen · door {result.created_by}
              </span>
            </div>
            <pre className="scroll-thin max-h-[420px] overflow-auto p-3 font-mono text-xs leading-5">
              {result.code.split('\n').map((ln, idx) => {
                const { cls, text } = highlightNcLine(ln, result.dialect)
                return (
                  <div key={idx} className={cls}>
                    {text || ' '}
                  </div>
                )
              })}
            </pre>
          </div>
        </>
      )}

      {/* Previous NC artifacts */}
      {history.length > 0 && (
        <div className="border-t border-slate-800 pt-2">
          <div className="field-label mb-1">Eerder gegenereerde NC-skeletten ({history.length})</div>
          <div className="flex flex-wrap gap-1.5">
            {history.slice(0, 8).map((h) => (
              <a
                key={h.id}
                href={h.download_url}
                download={h.filename}
                className="rounded border border-slate-700 bg-slate-900/80 px-2.5 py-1 font-mono text-[11px] text-slate-200 hover:border-sky-500"
              >
                ↓ {h.filename} (Op{h.setup_index} · {h.created_by})
              </a>
            ))}
          </div>
        </div>
      )}
    </section>
  )
}
