import { useEffect, useState } from 'react'
import {
  api,
  type CAMConfig,
  type MachineProfile,
  type WatchfolderStatus,
  type WebhookConfig,
  type WebhookDeliveryRecord,
} from '../api/client'

const AVAILABLE_EVENTS = [
  'job.created',
  'job.ready',
  'job.approved',
  'nc.generated',
  'qc.passed',
  'qc.failed',
  'quote.calculated',
]

/** v3.0 Agent 20: Machine profiles, Watch-folder monitor & HMAC-signed Webhooks settings. */
export default function IntegrationsSettings() {
  const [wf, setWf] = useState<WatchfolderStatus | null>(null)
  const [camCfg, setCamCfg] = useState<CAMConfig | null>(null)
  const [machines, setMachines] = useState<MachineProfile[]>([])
  const [webhooks, setWebhooks] = useState<WebhookConfig[]>([])
  const [deliveries, setDeliveries] = useState<WebhookDeliveryRecord[]>([])
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)

  const refresh = () => {
    api.watchfolderStatus().then(setWf).catch(() => undefined)
    api.getCamConfig().then(setCamCfg).catch(() => undefined)
    api.getMachines().then((l) => setMachines(l.profiles)).catch((e: Error) => setMsg({ ok: false, text: `Machineprofielen laden mislukt: ${e.message}` }))
    api.getWebhooks().then((c) => setWebhooks(c.webhooks)).catch(() => undefined)
    api.listWebhookDeliveries().then(setDeliveries).catch(() => undefined)
  }

  useEffect(() => {
    refresh()
  }, [])

  const onScanNow = async () => {
    setBusy(true)
    try {
      const r = await api.watchfolderScan()
      setMsg({ ok: true, text: `Watch-folder scan voltooid: ${r.processed} bestand(en) verwerkt.` })
      refresh()
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) })
    } finally {
      setBusy(false)
    }
  }

  const onSaveWebhooks = async () => {
    setBusy(true)
    try {
      const saved = await api.putWebhooks({ schema_version: '1.0', webhooks })
      setWebhooks(saved.webhooks)
      setMsg({ ok: true, text: 'Webhooks opgeslagen in data/webhooks.json' })
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) })
    } finally {
      setBusy(false)
    }
  }

  const onTestWebhook = async (whId: string) => {
    setBusy(true)
    try {
      const res = await api.testWebhook({ webhook_id: whId })
      setMsg({
        ok: res.status === 'DELIVERED',
        text: `Test-event (${whId}): ${res.status}${res.last_http_status ? ` (HTTP ${res.last_http_status})` : ''}${res.last_error ? ` — ${res.last_error}` : ''}`,
      })
      api.listWebhookDeliveries().then(setDeliveries).catch(() => undefined)
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) })
    } finally {
      setBusy(false)
    }
  }

  const onRetryDelivery = async (id: string) => {
    try {
      await api.retryWebhookDelivery(id)
      api.listWebhookDeliveries().then(setDeliveries).catch(() => undefined)
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) })
    }
  }

  return (
    <div className="space-y-4">
      {msg && (
        <div
          className={`rounded-md border px-3 py-2 text-sm ${
            msg.ok
              ? 'border-emerald-700 bg-emerald-950/40 text-emerald-200'
              : 'border-rose-700 bg-rose-950/40 text-rose-200'
          }`}
        >
          {msg.text}
        </div>
      )}

      {/* 1. Watch-folder status */}
      <section className="panel space-y-3 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-slate-100">Watch-folder (Drop-in Ingest)</h3>
            <p className="font-mono text-xs text-slate-400">{wf?.inbox_dir ?? 'data/inbox'}</p>
          </div>
          <div className="flex items-center gap-2">
            <span
              className={`rounded px-2 py-0.5 text-xs font-semibold ${
                wf?.running ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-800 text-slate-400'
              }`}
            >
              {wf?.running ? 'ACTIEF' : 'GESTOPT'}
            </span>
            <button className="btn" disabled={busy} onClick={() => void onScanNow()}>
              Nu scannen
            </button>
          </div>
        </div>

        {wf && (
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {[
              ['incoming/', wf.incoming_count, 'text-sky-300'],
              ['processing/', wf.processing_count, 'text-amber-300'],
              ['processed/', wf.processed_count, 'text-emerald-300'],
              ['failed/', wf.failed_count, 'text-rose-300'],
            ].map(([lbl, count, cls]) => (
              <div key={String(lbl)} className="rounded border border-slate-800 bg-slate-950 p-2.5">
                <div className="font-mono text-[11px] text-slate-400">{lbl}</div>
                <div className={`font-mono text-xl font-bold ${cls}`}>{count}</div>
              </div>
            ))}
          </div>
        )}

        {wf && wf.recent_files.length > 0 && (
          <div className="max-h-48 overflow-auto rounded border border-slate-800">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-900 text-[11px] uppercase text-slate-400">
                <tr>
                  <th className="px-2 py-1">Bestand</th>
                  <th className="px-2 py-1">Status</th>
                  <th className="px-2 py-1">Job</th>
                  <th className="px-2 py-1">Tijdstip</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {wf.recent_files.map((f) => (
                  <tr key={f.sha256}>
                    <td className="px-2 py-1 font-mono text-slate-200">{f.original_filename}</td>
                    <td className="px-2 py-1">{f.status}</td>
                    <td className="px-2 py-1 font-mono text-sky-300">{f.job_id ?? f.error_message ?? '—'}</td>
                    <td className="px-2 py-1 text-slate-400">{f.ingested_at.slice(0, 19).replace('T', ' ')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* 2. Configured CNC Machine Profiles */}
      <section className="panel space-y-2 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-slate-100">Hybride CAM (v3.5) &amp; Tool Library Sync</h3>
          <div className="flex flex-wrap gap-2">
            <button
              className="btn"
              disabled={busy}
              onClick={() => {
                setBusy(true)
                api
                  .syncToolsFreecad()
                  .then((r) => setMsg({ ok: true, text: `${r.tool_count} FreeCAD ToolBits gesynchroniseerd naar ${r.toolbits_dir}` }))
                  .catch((e: Error) => setMsg({ ok: false, text: e.message }))
                  .finally(() => setBusy(false))
              }}
            >
              Sync FreeCAD ToolBits (.fctb/.fctl)
            </button>
            <a className="btn btn-primary" href="/api/tools/export/fusion.json" download="pdf_to_step_fusion_tools.json">
              Exporteer Fusion Tool Library (.json)
            </a>
          </div>
        </div>
        {camCfg && (
          <div className="flex flex-wrap items-end gap-2 border-t border-slate-800 pt-2">
            <label className="min-w-[260px] flex-1">
              <span className="field-label">FreeCADCmd pad (leeg = auto-detect)</span>
              <input
                className="txt-input w-full font-mono text-xs"
                value={camCfg.freecad_cmd}
                onChange={(e) => setCamCfg({ ...camCfg, freecad_cmd: e.target.value })}
                placeholder="C:\Program Files\FreeCAD 1.1\bin\FreeCADCmd.exe"
              />
            </label>
            <label className="w-32">
              <span className="field-label">Timeout (s)</span>
              <input
                className="num-input w-full"
                type="number"
                value={camCfg.freecad_timeout_sec}
                onChange={(e) => setCamCfg({ ...camCfg, freecad_timeout_sec: Number(e.target.value) })}
              />
            </label>
            <button
              className="btn btn-primary"
              disabled={busy}
              onClick={() => {
                setBusy(true)
                api
                  .putCamConfig(camCfg)
                  .then((saved) => {
                    setCamCfg(saved)
                    setMsg({ ok: true, text: 'CAM-configuratie opgeslagen in data/cam_config.json' })
                  })
                  .catch((e: Error) => setMsg({ ok: false, text: e.message }))
                  .finally(() => setBusy(false))
              }}
            >
              CAM Opslaan
            </button>
          </div>
        )}
      </section>

      <section className="panel space-y-2 p-3">
        <h3 className="text-sm font-semibold text-slate-100">CNC Machineprofielen (data/machine_profiles.json)</h3>
        <div className="grid gap-2 md:grid-cols-3">
          {machines.map((m) => (
            <div key={m.id} className="rounded border border-slate-800 bg-slate-950 p-2.5 text-xs">
              <div className="font-semibold text-slate-100">{m.name}</div>
              <div className="font-mono text-[11px] text-sky-300">
                {m.id} · {m.dialect} ({m.file_extension})
              </div>
              <div className="mt-1 text-slate-400">
                {m.axes}-assig · 3+2: {m.supports_tilted_planes ? 'Ja' : 'Nee'} · Max {m.max_rpm} RPM /{' '}
                {m.max_feed_mm_min} mm/min
              </div>
              <div className="font-mono text-[11px] text-slate-400">
                Bereik: {m.travel_limits_mm.x} × {m.travel_limits_mm.y} × {m.travel_limits_mm.z} mm
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* 3. Webhooks CRUD & Delivery Outbox */}
      <section className="panel space-y-3 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-slate-100">Webhooks (HMAC-SHA256 Outbox)</h3>
            <p className="text-xs text-slate-400">
              Events worden ondertekend met <code className="text-slate-200">X-Signature-256</code> en automatisch
              herhaald bij fouten.
            </p>
          </div>
          <div className="flex gap-2">
            <button
              className="btn"
              onClick={() =>
                setWebhooks([
                  ...webhooks,
                  {
                    id: `wh_${webhooks.length + 1}`,
                    name: 'ERP / n8n Webhook',
                    url: 'http://127.0.0.1:5678/webhook/pdf-to-step',
                    secret: '',
                    events: ['job.ready', 'job.approved', 'qc.passed', 'qc.failed'],
                    enabled: true,
                  },
                ])
              }
            >
              + Webhook
            </button>
            <button className="btn btn-primary" disabled={busy} onClick={() => void onSaveWebhooks()}>
              Opslaan
            </button>
          </div>
        </div>

        <div className="space-y-2">
          {webhooks.map((wh, idx) => (
            <div key={idx} className="space-y-2 rounded border border-slate-800 bg-slate-950 p-3 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <input
                  className="txt-input w-28 font-mono"
                  value={wh.id}
                  onChange={(e) => setWebhooks(webhooks.map((x, i) => (i === idx ? { ...x, id: e.target.value } : x)))}
                  placeholder="id"
                />
                <input
                  className="txt-input min-w-[200px] flex-1"
                  value={wh.url}
                  onChange={(e) => setWebhooks(webhooks.map((x, i) => (i === idx ? { ...x, url: e.target.value } : x)))}
                  placeholder="https://..."
                />
                <input
                  className="txt-input w-40 font-mono"
                  type="password"
                  value={wh.secret}
                  onChange={(e) => setWebhooks(webhooks.map((x, i) => (i === idx ? { ...x, secret: e.target.value } : x)))}
                  placeholder="HMAC secret"
                />
                <label className="flex items-center gap-1 text-slate-300">
                  <input
                    type="checkbox"
                    checked={wh.enabled}
                    onChange={(e) =>
                      setWebhooks(webhooks.map((x, i) => (i === idx ? { ...x, enabled: e.target.checked } : x)))
                    }
                  />
                  Actief
                </label>
                <button className="btn" disabled={busy} onClick={() => void onTestWebhook(wh.id)}>
                  Test
                </button>
                <button
                  className="btn btn-danger"
                  onClick={() => setWebhooks(webhooks.filter((_, i) => i !== idx))}
                >
                  ×
                </button>
              </div>
              <div className="flex flex-wrap gap-2">
                {AVAILABLE_EVENTS.map((ev) => {
                  const checked = wh.events.includes(ev) || wh.events.includes('*')
                  return (
                    <label key={ev} className="flex items-center gap-1 text-[11px] text-slate-300">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) => {
                          const next = e.target.checked
                            ? Array.from(new Set([...wh.events, ev]))
                            : wh.events.filter((x) => x !== ev && x !== '*')
                          setWebhooks(webhooks.map((x, i) => (i === idx ? { ...x, events: next } : x)))
                        }}
                      />
                      <span className="font-mono">{ev}</span>
                    </label>
                  )
                })}
              </div>
            </div>
          ))}
          {webhooks.length === 0 && (
            <p className="text-xs text-slate-500">Nog geen webhooks geconfigureerd.</p>
          )}
        </div>

        {/* Recent deliveries */}
        {deliveries.length > 0 && (
          <div className="max-h-56 overflow-auto rounded border border-slate-800">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-900 text-[11px] uppercase text-slate-400">
                <tr>
                  <th className="px-2 py-1">Event</th>
                  <th className="px-2 py-1">Webhook</th>
                  <th className="px-2 py-1">Status</th>
                  <th className="px-2 py-1">Pogingen</th>
                  <th className="px-2 py-1">Detail</th>
                  <th className="px-2 py-1 text-right">Actie</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {deliveries.slice(0, 20).map((d) => (
                  <tr key={d.id}>
                    <td className="px-2 py-1 font-mono text-sky-300">{d.event_type}</td>
                    <td className="px-2 py-1 font-mono">{d.webhook_id}</td>
                    <td className="px-2 py-1 font-semibold">{d.status}</td>
                    <td className="px-2 py-1 font-mono">{d.attempts}</td>
                    <td className="px-2 py-1 text-slate-400">
                      {d.last_http_status ? `HTTP ${d.last_http_status}` : ''} {d.last_error ?? ''}
                    </td>
                    <td className="px-2 py-1 text-right">
                      {d.status !== 'DELIVERED' && (
                        <button className="btn text-[11px]" onClick={() => void onRetryDelivery(d.id)}>
                          Retry
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
