import { useCallback, useEffect, useState } from 'react'
import {
  api,
  type MultiSetupHandoffStatus,
  type MultiSetupPlan,
} from '../api/client'

const STATUS_STYLE: Record<MultiSetupHandoffStatus['status'], { label: string; cls: string }> = {
  PLANNED: { label: 'GEPLAND (WACHTRIJ)', cls: 'border-sky-700 bg-sky-500/15 text-sky-200' },
  RUNNING: { label: 'FUSION BEZIG…', cls: 'border-sky-500 bg-sky-500/25 text-sky-100 animate-pulse' },
  READY_FOR_CAM_REVIEW: {
    label: 'READY FOR CAM REVIEW (85%-HANDOFF)',
    cls: 'border-amber-500 bg-amber-500/20 text-amber-200',
  },
  APPROVED: { label: 'VRIJGEGEVEN (APPROVED)', cls: 'border-emerald-500 bg-emerald-500/20 text-emerald-200' },
  FAILED: { label: 'MISLUKT', cls: 'border-rose-600 bg-rose-500/20 text-rose-200' },
}

interface Props {
  jobId: string
  onHandoffChanged?: () => void
}

/** v4.8 Agent 36: Linked Op 1 -> Op 2 Multi-Setup Fusion 85%-Handoff Card, Collision Report & 5-Min Checklist. */
export default function MultiSetupHandoffCard({ jobId, onHandoffChanged }: Props) {
  const [plan, setPlan] = useState<MultiSetupPlan | null>(null)
  const [handoff, setHandoff] = useState<MultiSetupHandoffStatus | null>(null)
  const [checkedIds, setCheckedIds] = useState<Set<string>>(new Set())
  const [preferTurnMill, setPreferTurnMill] = useState(false)
  const [busy, setBusy] = useState<'plan' | 'send' | 'approve' | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const loadState = useCallback(() => {
    api
      .getMultiSetup(jobId)
      .then((st) => {
        setPlan(st.plan)
        setHandoff(st.latest_handoff)
        if (st.latest_handoff) {
          setCheckedIds(new Set(st.latest_handoff.checklist.filter((c) => c.checked).map((c) => c.item_id)))
        }
      })
      .catch(() => undefined)
  }, [jobId])

  useEffect(() => {
    setPlan(null)
    setHandoff(null)
    setErr(null)
    loadState()
  }, [loadState])

  const handlePlan = async () => {
    setBusy('plan')
    setErr(null)
    try {
      const p = await api.planMultiSetup(jobId, { prefer_turnmill_cy: preferTurnMill })
      setPlan(p)
      onHandoffChanged?.()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const handleSendToFusion = async () => {
    setBusy('send')
    setErr(null)
    try {
      const h = await api.sendMultiSetupToFusion(jobId, {
        plan: plan ?? undefined,
        prefer_turnmill_cy: preferTurnMill,
      })
      setHandoff(h)
      loadState()
      onHandoffChanged?.()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const handleApprove = async () => {
    const hid = handoff?.handoff_id ?? handoff?.id
    if (!hid) return
    setBusy('approve')
    setErr(null)
    try {
      const updated = await api.approveMultiSetupHandoff(jobId, hid, Array.from(checkedIds))
      setHandoff(updated)
      loadState()
      onHandoffChanged?.()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const toggleCheck = (itemId: string) => {
    setCheckedIds((prev) => {
      const n = new Set(prev)
      if (n.has(itemId)) n.delete(itemId)
      else n.add(itemId)
      return n
    })
  }

  const badge = handoff ? STATUS_STYLE[handoff.status] : null
  const collisionErrors = handoff?.collisions.filter((c) => c.severity === 'ERROR').length ?? 0

  return (
    <section className="panel space-y-3 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
        <div>
          <h3 className="text-sm font-semibold text-slate-100">
            Multi-Setup Fusion 85%-Handoff &amp; 5-Minuten Checklist
          </h3>
          <p className="text-xs text-slate-400">
            Bouwt één gekoppelde <code className="text-sky-300">.f3d</code> met <em>From Preceding Setup</em> rest-stock, fixture-bodies en botsingscontrole.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <label className="flex items-center gap-1 text-[11px] text-slate-300">
            <input
              type="checkbox"
              checked={preferTurnMill}
              onChange={(e) => setPreferTurnMill(e.target.checked)}
            />
            C/Y Turn-Mill
          </label>
          <button type="button" className="btn" disabled={busy !== null} onClick={() => void handlePlan()}>
            {busy === 'plan' ? 'Plannen…' : 'Plan Multi-Setup'}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy !== null}
            onClick={() => void handleSendToFusion()}
          >
            {busy === 'send' ? 'Wachtrij…' : 'Bouw 85%-klare .f3d in Fusion'}
          </button>
        </div>
      </div>

      {err && <div className="rounded border border-rose-800 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-200">{err}</div>}

      {/* Linked Op 1 -> Op 2 Setup Chain */}
      {plan && (
        <div className="grid gap-2 md:grid-cols-2">
          {plan.setups.map((st) => (
            <div key={st.setup_index} className="rounded-md border border-slate-800 bg-slate-950/70 p-2.5 space-y-1">
              <div className="flex flex-wrap items-center justify-between gap-1.5">
                <span className="font-mono text-xs font-bold text-sky-300">
                  Op {st.setup_index} · {st.name}
                </span>
                <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                  {st.machine_class}
                </span>
              </div>
              <div className="flex flex-wrap gap-1.5 text-[10px]">
                {st.stock_from_preceding_setup && (
                  <span className="rounded border border-emerald-700/70 bg-emerald-500/15 px-1.5 py-0.5 text-emerald-200">
                    ✓ From Preceding Setup (Rest-Stock)
                  </span>
                )}
                {st.fixture_artifact && (
                  <span className="rounded border border-indigo-700/70 bg-indigo-500/15 px-1.5 py-0.5 text-indigo-200">
                    Fixture: {st.fixture_artifact}
                  </span>
                )}
                {st.fusion_template_name && (
                  <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-slate-400">
                    {st.fusion_template_name}
                  </span>
                )}
              </div>
              <div className="text-[11px] text-slate-400">
                Spaanaandeel {Math.round(st.stock_removal_share * 100)}% · ~{st.estimated_tool_count} gereedschappen ·{' '}
                {st.complexity_mode}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Handoff Status, Collisions & Interactive 5-Min Checklist */}
      {handoff && (
        <div className="space-y-2.5 rounded-md border border-slate-800 bg-slate-950/80 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {badge && <span className={`rounded border px-2 py-0.5 text-[11px] font-bold ${badge.cls}`}>{badge.label}</span>}
              {!handoff.can_auto_release_nc && (
                <span className="rounded border border-rose-700/80 bg-rose-500/15 px-2 py-0.5 text-[11px] text-rose-200">
                  Directe NC geblokkeerd tot simulatie-akkoord
                </span>
              )}
              {handoff.approved_by && (
                <span className="font-mono text-[11px] text-emerald-300">
                  Goedgekeurd door {handoff.approved_by}
                </span>
              )}
            </div>
            <div className="flex flex-wrap gap-1.5">
              {handoff.f3d_download_url && (
                <a className="btn border-sky-600 text-sky-200" href={handoff.f3d_download_url}>
                  Download {handoff.f3d_filename || 'cam_multisetup.f3d'}
                </a>
              )}
              {handoff.status !== 'APPROVED' && (
                <button
                  type="button"
                  className="btn border-emerald-600 bg-emerald-600/25 text-emerald-100 hover:bg-emerald-600/40"
                  disabled={busy !== null}
                  onClick={() => void handleApprove()}
                >
                  {busy === 'approve' ? 'Bevestigen…' : '✓ Bevestig Fusion simulatie (Approve)'}
                </button>
              )}
            </div>
          </div>

          {handoff.collisions.length > 0 && (
            <div className="space-y-1">
              <div className="text-xs font-semibold text-rose-300">
                Houder-Botsingen &amp; Stickout Rapport ({collisionErrors} ERROR / {handoff.collisions.length} totaal)
              </div>
              {handoff.collisions.map((col, idx) => (
                <div
                  key={idx}
                  className={`rounded border px-2.5 py-1.5 text-xs ${
                    col.severity === 'ERROR'
                      ? 'border-rose-700 bg-rose-950/40 text-rose-200'
                      : 'border-amber-700 bg-amber-950/35 text-amber-200'
                  }`}
                >
                  <span className="font-mono font-bold">
                    [{col.severity}] Op {col.setup_index} · {col.operation_name}
                    {col.ld_ratio ? ` · L/D=${col.ld_ratio.toFixed(1)}` : ''}:
                  </span>{' '}
                  {col.message}
                </div>
              ))}
            </div>
          )}

          {handoff.checklist.length > 0 && (
            <div className="space-y-1">
              <div className="text-xs font-semibold text-slate-300">5-Minuten Programmeur Checklist:</div>
              <ul className="space-y-1">
                {handoff.checklist.map((item) => {
                  const isChecked = handoff.status === 'APPROVED' || checkedIds.has(item.item_id)
                  return (
                    <li key={item.item_id} className="flex items-start gap-2 text-xs">
                      <input
                        type="checkbox"
                        className="mt-0.5"
                        checked={isChecked}
                        disabled={handoff.status === 'APPROVED'}
                        onChange={() => toggleCheck(item.item_id)}
                      />
                      <span
                        className={
                          item.severity === 'ERROR'
                            ? 'text-rose-200'
                            : item.severity === 'WARNING'
                              ? 'text-amber-200'
                              : 'text-slate-300'
                        }
                      >
                        {item.description}
                      </span>
                    </li>
                  )
                })}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
