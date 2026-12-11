import { useEffect, useMemo, useState } from 'react'
import {
  api,
  type QCInspectionPlan,
  type QCSessionDetail,
  type QCSessionSummary,
  type QCSpecItem,
  type TailscaleUser,
} from '../api/client'
import { PageHeader } from '../components/BatchDashboard'
import { navigate } from '../router'

function liveStatus(
  item: QCSpecItem,
  valStr: string | undefined,
  boolVal: boolean | null | undefined,
): { status: 'PASS' | 'FAIL' | 'PENDING'; devUm: number | null } {
  if (item.check_type === 'dimension' && item.min_mm !== null && item.max_mm !== null) {
    if (!valStr || valStr.trim() === '') return { status: 'PENDING', devUm: null }
    const num = Number(valStr.replace(',', '.'))
    if (!Number.isFinite(num)) return { status: 'PENDING', devUm: null }
    const ok = num >= item.min_mm - 1e-6 && num <= item.max_mm + 1e-6
    const devUm = item.nominal_mm !== null ? Math.round((num - item.nominal_mm) * 10000) / 10 : null
    return { status: ok ? 'PASS' : 'FAIL', devUm }
  }
  if (boolVal === null || boolVal === undefined) return { status: 'PENDING', devUm: null }
  return { status: boolVal ? 'PASS' : 'FAIL', devUm: null }
}

/** v3.0 Agent 20: Tablet-friendly live QC measurement entry page (/jobs/:jobId/qc). */
export default function QcInspectionPage({ jobId }: { jobId: string }) {
  const [user, setUser] = useState<TailscaleUser | null>(null)
  const [plan, setPlan] = useState<QCInspectionPlan | null>(null)
  const [sessions, setSessions] = useState<QCSessionSummary[]>([])
  const [active, setActive] = useState<QCSessionDetail | null>(null)
  const [batchId, setBatchId] = useState('')
  const [serialNumber, setSerialNumber] = useState('SN001')
  const [notes, setNotes] = useState('')
  const [numInputs, setNumInputs] = useState<Record<string, string>>({})
  const [boolInputs, setBoolInputs] = useState<Record<string, boolean | null>>({})
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [cycEstMin, setCycEstMin] = useState('')
  const [cycActMin, setCycActMin] = useState('')
  const [cycSetupMin, setCycSetupMin] = useState('')
  const [cycSaving, setCycSaving] = useState(false)

  const hydrateSession = (detail: QCSessionDetail) => {
    setActive(detail)
    setNotes(detail.notes ?? '')
    const nums: Record<string, string> = {}
    const bools: Record<string, boolean | null> = {}
    for (const m of detail.measurements) {
      if (m.measured_mm !== null) nums[m.balloon_id] = String(m.measured_mm)
      if (m.bool_result !== null) bools[m.balloon_id] = m.bool_result
    }
    setNumInputs(nums)
    setBoolInputs(bools)
  }

  useEffect(() => {
    api.getAuthMe().then(setUser).catch(() => undefined)
    api.getQcPlan(jobId).then(setPlan).catch((e: Error) => setErr(e.message))
    api.listQcSessions(jobId).then((list) => {
      setSessions(list)
      const qSess = new URLSearchParams(window.location.search).get('session')
      const targetId = qSess || list[0]?.id
      if (targetId) {
        api.getQcSession(targetId).then(hydrateSession).catch(() => undefined)
      }
    }).catch(() => undefined)
  }, [jobId])

  const onCreateSession = async () => {
    if (!serialNumber.trim()) return
    setBusy(true)
    setErr(null)
    try {
      const created = await api.createQcSession(jobId, {
        serial_number: serialNumber.trim(),
        batch_id: batchId.trim() || null,
      })
      hydrateSession(created)
      api.listQcSessions(jobId).then(setSessions).catch(() => undefined)
      setMsg(`Sessie gestart voor ${created.serial_number}`)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const saveOne = async (
    balloonId: string,
    patch: { measured_mm?: number | null; bool_result?: boolean | null },
  ) => {
    if (!active) return
    setErr(null)
    try {
      const updated = await api.patchQcMeasurements(active.id, {
        measurements: [{ balloon_id: balloonId, ...patch }],
      })
      setActive(updated)
      api.listQcSessions(jobId).then(setSessions).catch(() => undefined)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    }
  }

  const saveAll = async () => {
    if (!active || !plan) return
    setBusy(true)
    setErr(null)
    setMsg(null)
    try {
      const measurements = plan.items
        .map((it) => {
          if (it.check_type === 'dimension' && it.min_mm !== null) {
            const raw = (numInputs[it.balloon_id] ?? '').trim().replace(',', '.')
            if (!raw) return null
            const num = Number(raw)
            if (!Number.isFinite(num)) return null
            return { balloon_id: it.balloon_id, measured_mm: num }
          }
          const b = boolInputs[it.balloon_id]
          if (b === null || b === undefined) return null
          return { balloon_id: it.balloon_id, bool_result: b }
        })
        .filter((x): x is NonNullable<typeof x> => x !== null)

      if (measurements.length === 0) {
        setErr('Vul eerst minstens één meetwaarde in.')
        return
      }
      const updated = await api.patchQcMeasurements(active.id, { measurements, notes: notes || null })
      hydrateSession(updated)
      api.listQcSessions(jobId).then(setSessions).catch(() => undefined)
      setMsg(`Opgeslagen — eindoordeel: ${updated.overall_status}`)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const liveCounts = useMemo(() => {
    if (!plan) return { pass: 0, fail: 0, total: 0 }
    let pass = 0
    let fail = 0
    for (const it of plan.items) {
      const st = liveStatus(it, numInputs[it.balloon_id], boolInputs[it.balloon_id]).status
      if (st === 'PASS') pass += 1
      if (st === 'FAIL') fail += 1
    }
    return { pass, fail, total: plan.items.length }
  }, [plan, numInputs, boolInputs])

  return (
    <div className="flex h-full flex-col bg-slate-950">
      <PageHeader
        title={`Eindcontrole (QC) · ${plan?.part_name ?? jobId}`}
        subtitle={user ? `Controleur: ${user.name} (${user.login})` : undefined}
      />

      <div className="scroll-thin min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
        {/* Session selector & creator bar */}
        <section className="panel flex flex-wrap items-end gap-3 p-4">
          <div className="min-w-[180px]">
            <span className="field-label">Nieuwe meting starten</span>
            <div className="flex gap-2">
              <input
                className="txt-input min-h-[48px] w-32 text-base"
                placeholder="Batch"
                value={batchId}
                onChange={(e) => setBatchId(e.target.value)}
              />
              <input
                className="txt-input min-h-[48px] w-36 font-mono text-base"
                placeholder="SN001"
                value={serialNumber}
                onChange={(e) => setSerialNumber(e.target.value)}
              />
              <button
                className="btn btn-primary min-h-[48px] px-4 text-base font-semibold"
                disabled={busy || !serialNumber.trim()}
                onClick={() => void onCreateSession()}
              >
                + Start sessie
              </button>
            </div>
          </div>

          {sessions.length > 0 && (
            <label className="min-w-[220px]">
              <span className="field-label">Bestaande sessie openen</span>
              <select
                className="sel-input min-h-[48px] w-full text-base"
                value={active?.id ?? ''}
                onChange={(e) => {
                  const sid = e.target.value
                  if (sid) api.getQcSession(sid).then(hydrateSession).catch(() => undefined)
                }}
              >
                <option value="">Kies sessie…</option>
                {sessions.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.serial_number} · {s.overall_status} ({s.passed_count}/{s.total_items})
                  </option>
                ))}
              </select>
            </label>
          )}

          <div className="ml-auto flex flex-wrap gap-2">
            <button
              className="btn min-h-[48px] px-4 text-base"
              onClick={() => navigate(`/kiosk`)}
            >
              Naar Kiosk
            </button>
            <a
              className="btn min-h-[48px] px-4 text-base"
              href={`/api/jobs/${jobId}/qc/plan.pdf`}
              target="_blank"
              rel="noreferrer"
            >
              Blanco PDF
            </a>
            {active && (
              <a
                className="btn btn-primary min-h-[48px] px-4 text-base font-semibold"
                href={active.report_pdf_url}
                target="_blank"
                rel="noreferrer"
              >
                Download Klant-PDF ({active.serial_number})
              </a>
            )}
          </div>
        </section>

        {err && <div className="rounded border border-rose-700 bg-rose-950/60 p-3 text-sm text-rose-200">{err}</div>}
        {msg && <div className="rounded border border-emerald-700 bg-emerald-950/50 p-3 text-sm text-emerald-200">{msg}</div>}

        {/* Active session measurement cards */}
        {active && plan ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-700 bg-slate-900 p-4">
              <div className="space-y-0.5">
                <div className="text-lg font-bold text-slate-100">
                  Werkstuk {active.serial_number} {active.batch_id ? `· Batch ${active.batch_id}` : ''}
                </div>
                <div className="text-sm text-slate-400">
                  Controleur: {active.inspector} · {plan.part_number ?? plan.part_name} · {plan.material ?? '-'}
                </div>
              </div>
              <div className="flex items-center gap-3">
                <div className="text-right text-sm">
                  <div className="font-mono font-bold text-emerald-300">{liveCounts.pass} PASS</div>
                  <div className="font-mono font-bold text-rose-300">{liveCounts.fail} FAIL</div>
                </div>
                <span
                  className={`rounded-md border px-4 py-2 text-lg font-bold ${
                    active.overall_status === 'PASSED'
                      ? 'border-emerald-500 bg-emerald-500/20 text-emerald-200'
                      : active.overall_status === 'FAILED'
                        ? 'border-rose-500 bg-rose-500/20 text-rose-200'
                        : 'border-amber-500 bg-amber-500/20 text-amber-200'
                  }`}
                >
                  {active.overall_status}
                </span>
              </div>
            </div>

            <div className="space-y-2.5">
              {plan.items.map((it) => {
                const live = liveStatus(it, numInputs[it.balloon_id], boolInputs[it.balloon_id])
                const borderCls =
                  live.status === 'PASS'
                    ? 'border-emerald-500/80 bg-emerald-950/25'
                    : live.status === 'FAIL'
                      ? 'border-rose-500/80 bg-rose-950/30'
                      : 'border-slate-700 bg-slate-900/70'

                return (
                  <div
                    key={it.balloon_id}
                    className={`flex flex-wrap items-center justify-between gap-3 rounded-lg border-2 p-3.5 transition-colors ${borderCls}`}
                  >
                    <div className="min-w-[240px] flex-1">
                      <div className="flex items-center gap-2">
                        <span className="rounded bg-sky-500/20 px-2 py-0.5 font-mono text-sm font-bold text-sky-200">
                          {it.balloon_id}
                        </span>
                        <span className="text-base font-semibold text-slate-100">{it.label}</span>
                        {it.critical && (
                          <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-xs font-semibold text-amber-200">
                            KRITISCH
                          </span>
                        )}
                      </div>
                      <div className="mt-1 flex flex-wrap gap-3 font-mono text-sm text-slate-300">
                        {it.nominal_mm !== null && <span>Nom: {it.nominal_mm.toFixed(3)} mm</span>}
                        {it.tolerance_class && <span>Klasse: {it.tolerance_class}</span>}
                        {it.min_mm !== null && it.max_mm !== null && (
                          <span className="font-semibold text-sky-200">
                            Grenzen: {it.min_mm.toFixed(3)} .. {it.max_mm.toFixed(3)} mm
                          </span>
                        )}
                        <span className="font-sans text-slate-400">Meetmiddel: {it.suggested_instrument}</span>
                      </div>
                    </div>

                    {/* Input control */}
                    {it.check_type === 'dimension' && it.min_mm !== null ? (
                      <div className="flex items-center gap-3">
                        <input
                          type="number"
                          step="0.001"
                          inputMode="decimal"
                          placeholder={it.nominal_mm !== null ? it.nominal_mm.toFixed(3) : '0.000'}
                          value={numInputs[it.balloon_id] ?? ''}
                          onChange={(e) => setNumInputs((prev) => ({ ...prev, [it.balloon_id]: e.target.value }))}
                          onBlur={(e) => {
                            const v = Number(e.target.value.replace(',', '.'))
                            if (e.target.value.trim() !== '' && Number.isFinite(v)) {
                              void saveOne(it.balloon_id, { measured_mm: v })
                            }
                          }}
                          className={`min-h-[52px] w-40 rounded-md border-2 bg-slate-950 px-3 font-mono text-xl font-bold text-slate-100 focus:outline-none ${
                            live.status === 'PASS'
                              ? 'border-emerald-500 text-emerald-200'
                              : live.status === 'FAIL'
                                ? 'border-rose-500 text-rose-200'
                                : 'border-slate-600'
                          }`}
                        />
                        <div className="w-28 text-right font-mono">
                          <div
                            className={`text-base font-bold ${
                              live.status === 'PASS'
                                ? 'text-emerald-300'
                                : live.status === 'FAIL'
                                  ? 'text-rose-300'
                                  : 'text-slate-500'
                            }`}
                          >
                            {live.status}
                          </div>
                          {live.devUm !== null && (
                            <div className="text-xs text-slate-300">
                              {live.devUm >= 0 ? `+${live.devUm}` : live.devUm} µm
                            </div>
                          )}
                        </div>
                      </div>
                    ) : (
                      <div className="flex items-center gap-2">
                        <button
                          className={`min-h-[52px] min-w-[100px] rounded-md border-2 px-4 text-base font-bold ${
                            boolInputs[it.balloon_id] === true
                              ? 'border-emerald-400 bg-emerald-600 text-white'
                              : 'border-slate-600 bg-slate-800 text-slate-200'
                          }`}
                          onClick={() => {
                            setBoolInputs((prev) => ({ ...prev, [it.balloon_id]: true }))
                            void saveOne(it.balloon_id, { bool_result: true })
                          }}
                        >
                          GO / OK
                        </button>
                        <button
                          className={`min-h-[52px] min-w-[100px] rounded-md border-2 px-4 text-base font-bold ${
                            boolInputs[it.balloon_id] === false
                              ? 'border-rose-400 bg-rose-600 text-white'
                              : 'border-slate-600 bg-slate-800 text-slate-200'
                          }`}
                          onClick={() => {
                            setBoolInputs((prev) => ({ ...prev, [it.balloon_id]: false }))
                            void saveOne(it.balloon_id, { bool_result: false })
                          }}
                        >
                          NO-GO
                        </button>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>

            <section className="panel flex flex-wrap items-end gap-3 p-4">
              <label className="min-w-[260px] flex-1">
                <span className="field-label">Opmerkingen controleur</span>
                <input
                  className="txt-input min-h-[48px] w-full text-base"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Optionele opmerking voor op het klant-PDF…"
                />
              </label>
              <button
                className="btn btn-primary min-h-[52px] px-6 text-base font-bold"
                disabled={busy}
                onClick={() => void saveAll()}
              >
                {busy ? 'Opslaan…' : 'Alles opslaan & eindoordeel bijwerken'}
              </button>
            </section>

            <section className="panel flex flex-wrap items-end gap-3 p-4">
              <div className="w-full text-xs font-semibold uppercase tracking-wide text-slate-400">
                Closed-loop terugkoppeling (v6.5) — Werkelijke machinetijd loggen
              </div>
              <label className="w-36">
                <span className="field-label">Geschat (min)</span>
                <input
                  className="txt-input min-h-[44px] w-full font-mono text-base"
                  value={cycEstMin}
                  onChange={(e) => setCycEstMin(e.target.value)}
                  placeholder="bv. 12"
                />
              </label>
              <label className="w-36">
                <span className="field-label">Werkelijk (min)</span>
                <input
                  className="txt-input min-h-[44px] w-full font-mono text-base"
                  value={cycActMin}
                  onChange={(e) => setCycActMin(e.target.value)}
                  placeholder="bv. 14.5"
                />
              </label>
              <label className="w-40">
                <span className="field-label">Omsteltijd (min, opt.)</span>
                <input
                  className="txt-input min-h-[44px] w-full font-mono text-base"
                  value={cycSetupMin}
                  onChange={(e) => setCycSetupMin(e.target.value)}
                  placeholder="bv. 30"
                />
              </label>
              <button
                className="btn min-h-[44px] px-4 text-sm font-semibold"
                disabled={cycSaving || !cycEstMin.trim() || !cycActMin.trim()}
                onClick={async () => {
                  const est = Number(cycEstMin.replace(',', '.'))
                  const act = Number(cycActMin.replace(',', '.'))
                  const setup = cycSetupMin.trim() ? Number(cycSetupMin.replace(',', '.')) : null
                  if (!Number.isFinite(est) || est <= 0 || !Number.isFinite(act) || act <= 0) {
                    setErr('Vul geldige cyclustijden (> 0 min) in.')
                    return
                  }
                  setCycSaving(true)
                  setErr(null)
                  try {
                    const matRaw = (plan?.material ?? '').toLowerCase()
                    const matGrp = matRaw.includes('rvs') || matRaw.includes('316') || matRaw.includes('304')
                      ? 'stainless'
                      : matRaw.includes('staal') || matRaw.includes('s355') || matRaw.includes('c45') || matRaw.includes('42crmo')
                        ? 'steel'
                        : matRaw.includes('pom') || matRaw.includes('kunststof')
                          ? 'plastic'
                          : 'aluminum'
                    await api.logCycleTime({
                      job_id: jobId,
                      machine_class: 'mill_3ax',
                      material_group: matGrp,
                      estimated_cycle_sec: Math.round(est * 60),
                      actual_cycle_sec: Math.round(act * 60),
                      actual_setup_min: setup != null && Number.isFinite(setup) ? setup : null,
                      notes: `QC sessie ${active.serial_number}`,
                    })
                    setCycEstMin('')
                    setCycActMin('')
                    setCycSetupMin('')
                    setMsg('Werkelijke cyclustijd gelogd voor v6.5 werkplaats-kalibratie.')
                  } catch (e) {
                    setErr(e instanceof Error ? e.message : String(e))
                  } finally {
                    setCycSaving(false)
                  }
                }}
              >
                {cycSaving ? 'Opslaan…' : 'Cyclustijd loggen'}
              </button>
              <button
                className="btn ml-auto min-h-[44px] px-3 text-xs text-sky-300"
                onClick={() => navigate('/accuracy')}
              >
                Naar kalibratie →
              </button>
            </section>
          </>
        ) : (
          <div className="panel p-6 text-center text-slate-400">
            Start hierboven een nieuwe QC-meetsessie voor een werkstuknummer (bijv. <span className="font-mono text-slate-200">SN001</span>).
          </div>
        )}
      </div>
    </div>
  )
}
