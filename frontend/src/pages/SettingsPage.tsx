import { useEffect, useState } from 'react'
import { api, validationLines, type LatheProfile, type MachineProfile, type PrinterProfile, type ShopRates, type ViseSpec } from '../api/client'
import { PageHeader } from '../components/BatchDashboard'
import IntegrationsSettings from '../components/IntegrationsSettings'
import { navigate } from '../router'

type Tab = 'machines' | 'printers' | 'vises' | 'rates' | 'integrations'

/** v2.0–v6.x settings: CNC machine profiles, 3D printers, workshop vises, shop rates, and CNC/ERP integrations. */
export default function SettingsPage({ tab }: { tab: Tab }) {
  return (
    <div className="flex h-full flex-col">
      <PageHeader title="Instellingen" />
      <div className="flex flex-wrap gap-1.5 border-b border-slate-800 px-3 py-2" role="tablist">
        {(
          [
            ['machines', 'Machineprofielen'],
            ['printers', '3D-Printers'],
            ['vises', 'Bankschroeven'],
            ['rates', 'Tarieven'],
            ['integrations', 'Integraties & CAM'],
          ] as const
        ).map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} className={`btn ${tab === k ? 'btn-primary' : ''}`}
            onClick={() => navigate(`/settings/${k}`)}>{label}</button>
        ))}
        <button className="btn" onClick={() => navigate('/tools')}>Gereedschap</button>
      </div>
      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto p-3">
        {tab === 'machines' ? <Machines /> : tab === 'printers' ? <Printers /> : tab === 'vises' ? <Vises /> : tab === 'rates' ? <Rates /> : <IntegrationsSettings />}
      </div>
    </div>
  )
}

function Machines() {
  const [profiles, setProfiles] = useState<MachineProfile[] | null>(null)
  const [lathes, setLathes] = useState<LatheProfile[]>([])
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)

  const load = () => {
    setMsg(null)
    api
      .getMachines()
      .then((lib) => setProfiles(lib.profiles))
      .catch((e: Error) => {
        setProfiles([])
        setMsg({ ok: false, text: `Kan /api/machines niet laden (${e.message}). Controleer of de backend recent is herstart.` })
      })
    api
      .getLathes()
      .then((lib) => setLathes(lib.profiles))
      .catch(() => undefined)
  }

  useEffect(() => {
    load()
  }, [])

  const upd = (i: number, patch: Partial<MachineProfile>) => {
    if (!profiles) return
    setProfiles(profiles.map((p, j) => (j === i ? { ...p, ...patch } : p)))
  }

  const addMachine = () => {
    if (!profiles) return
    setProfiles([
      ...profiles,
      {
        id: `cnc_machine_${profiles.length + 1}`,
        name: 'Nieuwe CNC Freesmachine',
        dialect: 'heidenhain_klartext',
        file_extension: '.h',
        axes: 3,
        supports_tilted_planes: false,
        tilted_plane_syntax: null,
        max_rpm: 12000,
        max_feed_mm_min: 6000,
        rapid_z_clearance_mm: 50,
        setup_clearance_mm: 2,
        default_preset_number: 1,
        default_work_offset: 'G54',
        travel_limits_mm: { x: 800, y: 500, z: 450 },
        coolant_m_code: 'M8',
        coolant_off_m_code: 'M9',
        spindle_cw_m_code: 'M3',
        program_end_m_code: 'M30',
      },
    ])
  }

  const save = async () => {
    if (!profiles) return
    setBusy(true)
    setMsg(null)
    try {
      const saved = await api.putMachines({ schema_version: '1.0', profiles })
      setProfiles(saved.profiles)
      setMsg({ ok: true, text: `${saved.profiles.length} CNC machineprofiel(en) opgeslagen in data/machine_profiles.json` })
    } catch (e) {
      setMsg({ ok: false, text: validationLines(e).join(' · ') })
    } finally {
      setBusy(false)
    }
  }

  if (profiles === null) return <p className="text-sm text-slate-500">Machineprofielen laden…</p>

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-slate-100">CNC Freesmachines (data/machine_profiles.json)</h2>
          <p className="text-xs text-slate-400">
            Gebruikt voor NC-skeletten (Tier 1), FreeCAD CAM (Tier 2), Fusion Bridge (Tier 3) en bereikcontroles.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button className="btn" onClick={load}>Herladen</button>
          <button className="btn" onClick={addMachine}>+ Freesmachine</button>
          <button className="btn btn-primary" disabled={busy} onClick={() => void save()}>
            {busy ? 'Opslaan…' : 'Opslaan'}
          </button>
        </div>
      </div>

      {msg && (
        <div className={`rounded border px-3 py-2 text-xs ${msg.ok ? 'border-emerald-700 bg-emerald-950/40 text-emerald-200' : 'border-rose-700 bg-rose-950/40 text-rose-200'}`}>
          {msg.text}
        </div>
      )}

      {profiles.length === 0 ? (
        <section className="panel p-4 text-sm text-slate-400">
          Geen freesmachineprofielen gevonden. Klik op <strong>+ Freesmachine</strong> om er een toe te voegen of herstart de backend.
        </section>
      ) : (
        <div className="space-y-3">
          {profiles.map((m, i) => (
            <section key={`${m.id}-${i}`} className="panel space-y-2.5 p-3">
              <div className="flex flex-wrap items-center gap-2">
                <input
                  className="txt-input w-44 font-mono text-xs font-semibold"
                  value={m.id}
                  aria-label="machine id"
                  onChange={(e) => upd(i, { id: e.target.value })}
                />
                <input
                  className="txt-input min-w-[200px] flex-1"
                  value={m.name}
                  aria-label="machine naam"
                  onChange={(e) => upd(i, { name: e.target.value })}
                />
                <select
                  className="sel-input"
                  value={m.dialect}
                  onChange={(e) => {
                    const d = e.target.value as 'heidenhain_klartext' | 'iso_gcode'
                    upd(i, {
                      dialect: d,
                      file_extension: d === 'heidenhain_klartext' ? '.h' : '.nc',
                      coolant_m_code: d === 'heidenhain_klartext' ? 'M8' : 'M08',
                      coolant_off_m_code: d === 'heidenhain_klartext' ? 'M9' : 'M09',
                      spindle_cw_m_code: d === 'heidenhain_klartext' ? 'M3' : 'M03',
                    })
                  }}
                >
                  <option value="heidenhain_klartext">Heidenhain Klartext (.h)</option>
                  <option value="iso_gcode">ISO G-code / Fanuc / Haas (.nc)</option>
                </select>
                <button className="btn btn-danger" onClick={() => setProfiles(profiles.filter((_, j) => j !== i))}>
                  Verwijderen
                </button>
              </div>

              <div className="grid grid-cols-2 gap-2 sm:grid-cols-6">
                <label className="block">
                  <span className="field-label">Assen</span>
                  <select
                    className="sel-input w-full"
                    value={m.axes}
                    onChange={(e) => {
                      const axes = Number(e.target.value)
                      upd(i, {
                        axes,
                        supports_tilted_planes: axes >= 5 ? true : m.supports_tilted_planes,
                        tilted_plane_syntax: axes >= 5 ? (m.tilted_plane_syntax || 'PLANE_SPATIAL_STAY') : null,
                      })
                    }}
                  >
                    <option value={3}>3-assig</option>
                    <option value={4}>4-assig</option>
                    <option value={5}>5-assig (3+2)</option>
                  </select>
                </label>
                <label className="block">
                  <span className="field-label">Max RPM</span>
                  <input className="num-input w-full" type="number" step={500} value={m.max_rpm} onChange={(e) => upd(i, { max_rpm: Number(e.target.value) })} />
                </label>
                <label className="block">
                  <span className="field-label">Max voeding (mm/min)</span>
                  <input className="num-input w-full" type="number" step={100} value={m.max_feed_mm_min} onChange={(e) => upd(i, { max_feed_mm_min: Number(e.target.value) })} />
                </label>
                <label className="block">
                  <span className="field-label">Bereik X (mm)</span>
                  <input className="num-input w-full" type="number" step={10} value={m.travel_limits_mm.x}
                    onChange={(e) => upd(i, { travel_limits_mm: { ...m.travel_limits_mm, x: Number(e.target.value) } })} />
                </label>
                <label className="block">
                  <span className="field-label">Bereik Y (mm)</span>
                  <input className="num-input w-full" type="number" step={10} value={m.travel_limits_mm.y}
                    onChange={(e) => upd(i, { travel_limits_mm: { ...m.travel_limits_mm, y: Number(e.target.value) } })} />
                </label>
                <label className="block">
                  <span className="field-label">Bereik Z (mm)</span>
                  <input className="num-input w-full" type="number" step={10} value={m.travel_limits_mm.z}
                    onChange={(e) => upd(i, { travel_limits_mm: { ...m.travel_limits_mm, z: Number(e.target.value) } })} />
                </label>
              </div>

              <label className="inline-flex items-center gap-2 text-xs text-slate-300">
                <input
                  type="checkbox"
                  checked={m.supports_tilted_planes}
                  onChange={(e) =>
                    upd(i, {
                      supports_tilted_planes: e.target.checked,
                      tilted_plane_syntax: e.target.checked ? (m.tilted_plane_syntax || 'PLANE_SPATIAL_STAY') : null,
                    })
                  }
                />
                Ondersteunt 3+2 gekantelde vlakken (`PLANE SPATIAL` / `G68.2`)
              </label>
            </section>
          ))}
        </div>
      )}

      {/* Draaibanken & Turn-Mill profielen (v4.5 data/lathe_profiles.json) */}
      {lathes.length > 0 && (
        <section className="panel space-y-2 p-3">
          <h3 className="text-sm font-semibold text-slate-100">CNC Draaibanken &amp; Turn-Mill (data/lathe_profiles.json)</h3>
          <div className="grid gap-2 md:grid-cols-2">
            {lathes.map((l) => (
              <div key={l.id} className="rounded border border-slate-800 bg-slate-950 p-2.5 text-xs">
                <div className="font-semibold text-slate-100">{l.name}</div>
                <div className="font-mono text-xs text-sky-300">
                  {l.id} · {l.dialect} ({l.file_extension})
                </div>
                <div className="mt-1 text-slate-400">
                  Max draaidiameter Ø{l.max_swing_mm} mm · Max lengte {l.max_turning_length_mm} mm · G50 limiet {Math.min(l.max_rpm, l.chuck_max_rpm)} RPM
                </div>
                <div className="font-mono text-xs text-slate-400">
                  Aangedreven gereedschap: {l.has_live_tooling ? 'Ja' : 'Nee'} · C-as: {l.has_c_axis ? 'Ja' : 'Nee'} · Y-as: {l.has_y_axis ? 'Ja' : 'Nee'}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}

const VISE_FIELDS: [keyof ViseSpec, string][] = [
  ['jaw_width_mm', 'bekbreedte'], ['jaw_height_mm', 'bekhoogte'], ['jaw_depth_mm', 'bekdiepte'],
  ['max_opening_mm', 'max opening'], ['bolt_spacing_mm', 'boutafstand'], ['bolt_height_from_bottom_mm', 'bout hoogte'],
  ['bolt_clearance_dia_mm', 'boutgat Ø'], ['bolt_cbore_dia_mm', 'verzink Ø'], ['bolt_cbore_depth_mm', 'verzinkdiepte'],
  ['default_jaw_gap_mm', 'std opening'],
]

function Vises() {
  const [vises, setVises] = useState<ViseSpec[] | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const load = () => api.getVises().then((l) => setVises(l.vises)).catch((e: Error) => setMsg({ ok: false, text: e.message }))
  useEffect(() => void load(), [])
  if (!vises) return <p className="text-sm text-slate-500">Laden…</p>
  const upd = (i: number, k: keyof ViseSpec, v: string | number) => setVises(vises.map((x, j) => (j === i ? { ...x, [k]: v } : x)))
  const save = async () => {
    try {
      setVises((await api.putVises({ schema_version: '1.0', vises })).vises)
      setMsg({ ok: true, text: 'Bankschroeven opgeslagen' })
    } catch (e) {
      setMsg({ ok: false, text: validationLines(e).join(' · ') })
    }
  }
  return (
    <div className="space-y-3">
      {vises.map((v, i) => (
        <section key={i} className="panel p-3">
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <input className="txt-input w-40 font-semibold" value={v.id} aria-label="id" onChange={(e) => upd(i, 'id', e.target.value)} />
            <input className="txt-input min-w-0 flex-1" value={v.name} aria-label="naam" onChange={(e) => upd(i, 'name', e.target.value)} />
            <button className="btn btn-danger" onClick={() => setVises(vises.filter((_, j) => j !== i))}>Verwijderen</button>
          </div>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            {VISE_FIELDS.map(([k, label]) => (
              <label key={k} className="block">
                <span className="field-label">{label} (mm)</span>
                <input className="num-input" type="number" step={0.1} value={v[k] as number} onChange={(e) => upd(i, k, Number(e.target.value))} />
              </label>
            ))}
          </div>
        </section>
      ))}
      <div className="flex flex-wrap gap-2">
        <button className="btn" onClick={() => setVises([...vises, { ...vises[vises.length - 1], id: `vise_${vises.length + 1}`, name: '' }])}
          disabled={!vises.length}>+ Bankschroef</button>
        <button className="btn btn-primary" onClick={() => void save()}>Opslaan</button>
        {msg && <p className={`w-full text-sm ${msg.ok ? 'text-emerald-300' : 'text-rose-300'}`}>{msg.text}</p>}
      </div>
    </div>
  )
}

function Rates() {
  const [r, setR] = useState<ShopRates | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  useEffect(() => {
    api.getRates().then(setR).catch((e: Error) => setMsg({ ok: false, text: e.message }))
  }, [])
  if (!r) return <p className="text-sm text-slate-500">Laden…</p>
  const save = async () => {
    try {
      setR(await api.putRates(r))
      setMsg({ ok: true, text: 'Tarieven opgeslagen' })
    } catch (e) {
      setMsg({ ok: false, text: validationLines(e).join(' · ') })
    }
  }
  const num = (value: number, on: (v: number) => void, step = 0.1) => (
    <input className="num-input" type="number" step={step} value={value} onChange={(e) => on(Number(e.target.value))} />
  )
  return (
    <div className="space-y-3">
      <section className="panel p-3">
        <h3 className="field-label">Machines</h3>
        <div className="grid gap-3 sm:grid-cols-2">
          {(Object.keys(r.machines) as (keyof ShopRates['machines'])[]).map((k) => (
            <div key={k} className="grid grid-cols-3 gap-2">
              <span className="col-span-3 text-sm text-slate-200">{r.machines[k].label}</span>
              {([['hourly_rate', `${r.currency}/h`], ['tool_change_sec', 'wissel s'], ['load_unload_sec', 'in/uit s']] as const).map(([f, label]) => (
                <label key={f} className="block"><span className="field-label">{label}</span>
                  {num(r.machines[k][f], (v) => setR({ ...r, machines: { ...r.machines, [k]: { ...r.machines[k], [f]: v } } }))}
                </label>
              ))}
            </div>
          ))}
        </div>
      </section>
      <section className="panel p-3">
        <h3 className="field-label">Instellen (minuten) en algemeen</h3>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {(Object.keys(r.setup_minutes) as (keyof ShopRates['setup_minutes'])[]).map((k) => (
            <label key={k} className="block"><span className="field-label">{k.replace(/_/g, ' ')}</span>
              {num(r.setup_minutes[k], (v) => setR({ ...r, setup_minutes: { ...r.setup_minutes, [k]: v } }))}
            </label>
          ))}
          <label className="block"><span className="field-label">zaagverlies (factor)</span>
            {num(r.saw_waste_factor, (v) => setR({ ...r, saw_waste_factor: v }), 0.01)}</label>
          <label className="block"><span className="field-label">standaardmarge %</span>
            {num(r.margin_pct_default, (v) => setR({ ...r, margin_pct_default: v }), 1)}</label>
          <label className="block"><span className="field-label">fijnfrees-factor</span>
            {num(r.fine_finish_factor, (v) => setR({ ...r, fine_finish_factor: v }))}</label>
        </div>
      </section>
      <section className="panel overflow-x-auto p-3">
        <h3 className="field-label">Materialen</h3>
        <table className="w-full min-w-[760px] text-sm">
          <thead className="text-left text-xs uppercase tracking-wide text-slate-400">
            <tr><th className="py-1">groep</th><th>{r.currency}/kg</th><th>MRR cm³/min</th><th>nafrezen min/100 cm²</th><th>gat s</th><th>tap s</th><th>ruim s</th><th>η spaan</th></tr>
          </thead>
          <tbody>
            {Object.entries(r.materials).map(([g, m]) => (
              <tr key={g}>
                <td className="py-1 pr-2 text-slate-200">{g}</td>
                {(['price_per_kg', 'mrr_cm3_per_min', 'finish_min_per_100cm2', 'hole_sec_base', 'tap_sec', 'ream_sec', 'chip_load_efficiency'] as const).map((f) => (
                  <td key={f} className="pr-2">{num(m[f], (v) => setR({ ...r, materials: { ...r.materials, [g]: { ...m, [f]: v } } }))}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <div className="flex flex-wrap gap-2">
        <button className="btn btn-primary" onClick={() => void save()}>Opslaan</button>
        {msg && <p className={`w-full text-sm ${msg.ok ? 'text-emerald-300' : 'text-rose-300'}`}>{msg.text}</p>}
      </div>
    </div>
  )
}

function Printers() {
  const [profiles, setProfiles] = useState<PrinterProfile[] | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)

  const load = () => {
    setMsg(null)
    api
      .getPrinters()
      .then((lib) => setProfiles(lib.profiles))
      .catch((e: Error) => {
        setProfiles([])
        setMsg({ ok: false, text: `Kan /api/printers niet laden: ${e.message}` })
      })
  }

  useEffect(() => {
    load()
  }, [])

  const upd = (i: number, patch: Partial<PrinterProfile>) => {
    if (!profiles) return
    setProfiles(profiles.map((p, j) => (j === i ? { ...p, ...patch } : p)))
  }

  const addPrinter = () => {
    if (!profiles) return
    setProfiles([
      ...profiles,
      {
        id: `fdm_printer_${profiles.length + 1}`,
        name: 'Nieuwe FDM 3D-Printer',
        manufacturer: 'Prusa Research',
        kinematics: 'corexy',
        bed_x_mm: 250,
        bed_y_mm: 220,
        bed_z_mm: 250,
        nozzle_mm: 0.4,
        supported_nozzles_mm: [0.25, 0.4, 0.6, 0.8],
        enclosed: true,
        input_shaper: true,
        max_nozzle_c: 290,
        max_bed_c: 120,
        hourly_rate_eur: 2.2,
        speed_factor: 1.2,
        setup_minutes: 5,
        prusaslicer_profile: '',
        gcode_flavor: 'bgcode',
        prusalink_url: '',
        prusalink_api_key_env: '',
      },
    ])
  }

  const save = async () => {
    if (!profiles) return
    setBusy(true)
    setMsg(null)
    try {
      const saved = await api.putPrinters({ schema_version: '1.0', profiles })
      setProfiles(saved.profiles)
      setMsg({ ok: true, text: `${saved.profiles.length} 3D-printerprofiel(en) opgeslagen in data/config/printers.json` })
    } catch (e) {
      setMsg({ ok: false, text: validationLines(e).join(' · ') })
    } finally {
      setBusy(false)
    }
  }

  if (profiles === null) return <p className="text-sm text-slate-500">3D-printers laden…</p>

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-slate-100">FDM 3D-Printers (data/config/printers.json)</h2>
          <p className="text-xs text-slate-400">
            Gebruikt voor bouwvolume-controle, auto-oriëntatie, PrusaSlicer CLI, PrusaLink-upload en 3D-print offertes.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button className="btn" onClick={load}>Herladen</button>
          <button className="btn" onClick={addPrinter}>+ 3D-Printer</button>
          <button className="btn btn-primary" disabled={busy} onClick={() => void save()}>
            {busy ? 'Opslaan…' : 'Opslaan'}
          </button>
        </div>
      </div>

      {msg && (
        <div className={`rounded-md border px-3 py-2 text-xs ${msg.ok ? 'border-emerald-700/70 bg-emerald-500/10 text-emerald-200' : 'border-rose-700/70 bg-rose-500/10 text-rose-200'}`}>
          {msg.text}
        </div>
      )}

      <div className="space-y-3">
        {profiles.map((p, i) => (
          <section key={`${p.id}-${i}`} className="panel p-3 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <input className="txt-input w-44 font-mono text-xs" value={p.id} onChange={(e) => upd(i, { id: e.target.value })} placeholder="id" />
                <input className="txt-input w-56 font-semibold" value={p.name} onChange={(e) => upd(i, { name: e.target.value })} placeholder="Naam" />
              </div>
              <button className="btn btn-danger !px-2 text-xs" onClick={() => setProfiles(profiles.filter((_, j) => j !== i))}>
                Verwijder
              </button>
            </div>

            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-6">
              <label className="block"><span className="field-label">Bed X (mm)</span>
                <input type="number" className="num-input w-full" value={p.bed_x_mm} onChange={(e) => upd(i, { bed_x_mm: Number(e.target.value) || 200 })} /></label>
              <label className="block"><span className="field-label">Bed Y (mm)</span>
                <input type="number" className="num-input w-full" value={p.bed_y_mm} onChange={(e) => upd(i, { bed_y_mm: Number(e.target.value) || 200 })} /></label>
              <label className="block"><span className="field-label">Bed Z (mm)</span>
                <input type="number" className="num-input w-full" value={p.bed_z_mm} onChange={(e) => upd(i, { bed_z_mm: Number(e.target.value) || 200 })} /></label>
              <label className="block"><span className="field-label">Nozzle (mm)</span>
                <input type="number" step={0.05} className="num-input w-full" value={p.nozzle_mm} onChange={(e) => upd(i, { nozzle_mm: Number(e.target.value) || 0.4 })} /></label>
              <label className="block"><span className="field-label">Uurtarief (€/u)</span>
                <input type="number" step={0.1} className="num-input w-full" value={p.hourly_rate_eur} onChange={(e) => upd(i, { hourly_rate_eur: Number(e.target.value) || 0 })} /></label>
              <label className="block"><span className="field-label">Snelheidsfactor</span>
                <input type="number" step={0.05} className="num-input w-full" value={p.speed_factor} onChange={(e) => upd(i, { speed_factor: Number(e.target.value) || 1 })} /></label>
              <label className="block"><span className="field-label">Max nozzle (°C)</span>
                <input type="number" className="num-input w-full" value={p.max_nozzle_c} onChange={(e) => upd(i, { max_nozzle_c: Number(e.target.value) || 280 })} /></label>
              <label className="block"><span className="field-label">Max bed (°C)</span>
                <input type="number" className="num-input w-full" value={p.max_bed_c} onChange={(e) => upd(i, { max_bed_c: Number(e.target.value) || 100 })} /></label>
              <label className="col-span-2 block"><span className="field-label">PrusaLink URL (optioneel, bv. http://192.168.1.50)</span>
                <input className="txt-input w-full text-xs" value={p.prusalink_url} onChange={(e) => upd(i, { prusalink_url: e.target.value })} placeholder="http://192.168.1.x" /></label>
              <label className="col-span-2 block"><span className="field-label">PrusaLink API-key env-var (optioneel)</span>
                <input className="txt-input w-full font-mono text-xs" value={p.prusalink_api_key_env} onChange={(e) => upd(i, { prusalink_api_key_env: e.target.value })} placeholder="PRUSALINK_API_KEY" /></label>
            </div>

            <div className="flex flex-wrap gap-4 text-xs text-slate-300">
              <label className="flex items-center gap-1.5">
                <input type="checkbox" className="accent-sky-500" checked={p.enclosed} onChange={(e) => upd(i, { enclosed: e.target.checked })} />
                Gesloten behuizing (geschikt voor ASA / ABS / PC)
              </label>
              <label className="flex items-center gap-1.5">
                <input type="checkbox" className="accent-sky-500" checked={p.input_shaper} onChange={(e) => upd(i, { input_shaper: e.target.checked })} />
                Input Shaper
              </label>
            </div>
          </section>
        ))}
      </div>
    </div>
  )
}
