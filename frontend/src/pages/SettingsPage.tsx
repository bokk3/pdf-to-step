import { useEffect, useState } from 'react'
import { api, validationLines, type FilamentProfile, type LatheProfile, type MachineProfile, type PrinterNetworkProtocol, type PrinterProfile, type ShopRates, type ViseSpec } from '../api/client'
import { PageHeader } from '../components/BatchDashboard'
import IntegrationsSettings from '../components/IntegrationsSettings'
import SystemHealthPanel from '../components/SystemHealthPanel'
import { navigate } from '../router'

type Tab = 'machines' | 'printers' | 'vises' | 'rates' | 'integrations' | 'system'

/** Settings: CNC machine profiles, 3D printers, workshop vises, shop rates, integrations, and live system health/version. */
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
            ['system', 'Systeem & Versie'],
          ] as const
        ).map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} className={`btn ${tab === k ? 'btn-primary' : ''}`}
            onClick={() => navigate(`/settings/${k}`)}>{label}</button>
        ))}
        <button className="btn" onClick={() => navigate('/tools')}>Gereedschap</button>
      </div>
      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto p-3">
        {tab === 'machines' ? <Machines /> : tab === 'printers' ? <Printers /> : tab === 'vises' ? <Vises /> : tab === 'rates' ? <Rates /> : tab === 'system' ? <SystemHealthPanel /> : <IntegrationsSettings />}
      </div>
    </div>
  )
}

const CNC_PRESETS: Record<string, Omit<MachineProfile, 'id'>> = {
  generic_iso_3ax: {
    name: 'Standaard 3-As ISO / Fanuc (.nc)',
    dialect: 'iso_gcode',
    file_extension: '.nc',
    axes: 3,
    supports_tilted_planes: false,
    tilted_plane_syntax: null,
    max_rpm: 12000,
    max_feed_mm_min: 6000,
    rapid_z_clearance_mm: 50,
    setup_clearance_mm: 2,
    default_preset_number: 1,
    default_work_offset: 'G54',
    travel_limits_mm: { x: 600, y: 400, z: 350 },
    coolant_m_code: 'M08',
    coolant_off_m_code: 'M09',
    spindle_cw_m_code: 'M03',
    program_end_m_code: 'M30',
  },
  grbl_fluidnc_3ax: {
    name: 'GRBL / FluidNC 3-As (Open-Source, .nc)',
    dialect: 'iso_gcode',
    file_extension: '.nc',
    axes: 3,
    supports_tilted_planes: false,
    tilted_plane_syntax: null,
    max_rpm: 24000,
    max_feed_mm_min: 3000,
    rapid_z_clearance_mm: 25,
    setup_clearance_mm: 2,
    default_preset_number: 1,
    default_work_offset: 'G54',
    travel_limits_mm: { x: 400, y: 400, z: 120 },
    coolant_m_code: 'M8',
    coolant_off_m_code: 'M9',
    spindle_cw_m_code: 'M3',
    program_end_m_code: 'M30',
  },
  linuxcnc_3ax: {
    name: 'LinuxCNC 3-As (Open-Source, .ngc)',
    dialect: 'iso_gcode',
    file_extension: '.ngc',
    axes: 3,
    supports_tilted_planes: false,
    tilted_plane_syntax: null,
    max_rpm: 10000,
    max_feed_mm_min: 5000,
    rapid_z_clearance_mm: 50,
    setup_clearance_mm: 2,
    default_preset_number: 1,
    default_work_offset: 'G54',
    travel_limits_mm: { x: 700, y: 450, z: 400 },
    coolant_m_code: 'M8',
    coolant_off_m_code: 'M9',
    spindle_cw_m_code: 'M3',
    program_end_m_code: 'M2',
  },
  linuxcnc_5ax: {
    name: 'LinuxCNC 5-As 3+2 (Open-Source, .ngc)',
    dialect: 'iso_gcode',
    file_extension: '.ngc',
    axes: 5,
    supports_tilted_planes: true,
    tilted_plane_syntax: 'G68.2',
    max_rpm: 16000,
    max_feed_mm_min: 8000,
    rapid_z_clearance_mm: 60,
    setup_clearance_mm: 2,
    default_preset_number: 1,
    default_work_offset: 'G54',
    travel_limits_mm: { x: 650, y: 500, z: 450 },
    coolant_m_code: 'M8',
    coolant_off_m_code: 'M9',
    spindle_cw_m_code: 'M3',
    program_end_m_code: 'M2',
  },
  heidenhain_tnc: {
    name: 'Heidenhain TNC 640 / 620 (.h)',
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
}

const PRINTER_PRESETS: Record<string, Omit<PrinterProfile, 'id'>> = {
  generic_250: {
    name: 'Standaard CoreXY 250×250×250 (Generic)',
    manufacturer: 'Generic',
    kinematics: 'corexy',
    bed_x_mm: 250, bed_y_mm: 250, bed_z_mm: 250,
    nozzle_mm: 0.4, supported_nozzles_mm: [0.25, 0.4, 0.6, 0.8],
    enclosed: true, input_shaper: true, max_nozzle_c: 290, max_bed_c: 110,
    hourly_rate_eur: 2.2, speed_factor: 1.2, setup_minutes: 5,
    slicer_profile: '', gcode_flavor: 'gcode', network_protocol: 'none', network_url: '', network_api_key_env: '',
  },
  voron_24_350: {
    name: 'Voron 2.4 350 (Klipper / Moonraker)',
    manufacturer: 'Voron Design (Open-Source)',
    kinematics: 'corexy',
    bed_x_mm: 350, bed_y_mm: 350, bed_z_mm: 330,
    nozzle_mm: 0.4, supported_nozzles_mm: [0.4, 0.6, 0.8],
    enclosed: true, input_shaper: true, max_nozzle_c: 300, max_bed_c: 120,
    hourly_rate_eur: 2.8, speed_factor: 1.5, setup_minutes: 5,
    slicer_profile: '', gcode_flavor: 'gcode', network_protocol: 'moonraker', network_url: '', network_api_key_env: '',
  },
  bambu_p1s_x1c: {
    name: 'Bambu Lab P1S / X1C (256×256×256 · LAN-mode)',
    manufacturer: 'Bambu Lab',
    kinematics: 'corexy',
    bed_x_mm: 256, bed_y_mm: 256, bed_z_mm: 256,
    nozzle_mm: 0.4, supported_nozzles_mm: [0.2, 0.4, 0.6, 0.8],
    enclosed: true, input_shaper: true, max_nozzle_c: 300, max_bed_c: 110,
    hourly_rate_eur: 2.4, speed_factor: 1.45, setup_minutes: 4,
    slicer_profile: '', gcode_flavor: 'gcode', network_protocol: 'bambu_lan', network_url: '', network_api_key_env: 'BAMBU_ACCESS_CODE', bambu_serial: '', camera_url: '', web_ui_url: '',
  },
  bambu_a1_mini: {
    name: 'Bambu Lab A1 Mini (180×180×180 · LAN-mode)',
    manufacturer: 'Bambu Lab',
    kinematics: 'bedslinger',
    bed_x_mm: 180, bed_y_mm: 180, bed_z_mm: 180,
    nozzle_mm: 0.4, supported_nozzles_mm: [0.2, 0.4, 0.6, 0.8],
    enclosed: false, input_shaper: true, max_nozzle_c: 300, max_bed_c: 80,
    hourly_rate_eur: 1.5, speed_factor: 1.3, setup_minutes: 4,
    slicer_profile: '', gcode_flavor: 'gcode', network_protocol: 'bambu_lan', network_url: '', network_api_key_env: 'BAMBU_ACCESS_CODE', bambu_serial: '', camera_url: '', web_ui_url: '',
  },
  prusa_core_one: {
    name: 'Prusa CORE One (250×220×270)',
    manufacturer: 'Prusa Research',
    kinematics: 'corexy',
    bed_x_mm: 250, bed_y_mm: 220, bed_z_mm: 270,
    nozzle_mm: 0.4, supported_nozzles_mm: [0.25, 0.4, 0.6, 0.8],
    enclosed: true, input_shaper: true, max_nozzle_c: 290, max_bed_c: 120,
    hourly_rate_eur: 2.5, speed_factor: 1.35, setup_minutes: 5,
    slicer_profile: '', gcode_flavor: 'bgcode', network_protocol: 'prusalink', network_url: '', network_api_key_env: '',
  },
  prusa_mk4s: {
    name: 'Prusa MK4S (250×210×220)',
    manufacturer: 'Prusa Research',
    kinematics: 'bedslinger',
    bed_x_mm: 250, bed_y_mm: 210, bed_z_mm: 220,
    nozzle_mm: 0.4, supported_nozzles_mm: [0.25, 0.4, 0.6, 0.8],
    enclosed: false, input_shaper: true, max_nozzle_c: 290, max_bed_c: 120,
    hourly_rate_eur: 2.2, speed_factor: 1.25, setup_minutes: 5,
    slicer_profile: '', gcode_flavor: 'bgcode', network_protocol: 'prusalink', network_url: '', network_api_key_env: '',
  },
  creality_k1_ender: {
    name: 'Creality K1 / Ender-3 V3 (Klipper, 220×220×250)',
    manufacturer: 'Creality',
    kinematics: 'corexy',
    bed_x_mm: 220, bed_y_mm: 220, bed_z_mm: 250,
    nozzle_mm: 0.4, supported_nozzles_mm: [0.4, 0.6, 0.8],
    enclosed: true, input_shaper: true, max_nozzle_c: 300, max_bed_c: 100,
    hourly_rate_eur: 1.8, speed_factor: 1.35, setup_minutes: 5,
    slicer_profile: '', gcode_flavor: 'gcode', network_protocol: 'moonraker', network_url: '', network_api_key_env: '',
  },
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

  const addMachine = (presetKey?: string) => {
    if (!profiles) return
    const preset = (presetKey && CNC_PRESETS[presetKey]) || CNC_PRESETS.generic_iso_3ax
    const baseId = presetKey || `cnc_machine_${profiles.length + 1}`
    let uid = baseId
    let n = 2
    while (profiles.some((p) => p.id === uid)) {
      uid = `${baseId}_${n++}`
    }
    setProfiles([...profiles, { id: uid, ...preset, travel_limits_mm: { ...preset.travel_limits_mm } }])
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
          <h2 className="text-sm font-semibold text-slate-100">Substractief · CNC Machines (data/machine_profiles.json)</h2>
          <p className="text-xs text-slate-400">
            Configureer je eigen freesmachine (GRBL/FluidNC, LinuxCNC, ISO/Fanuc/Haas of Heidenhain) voor NC-skeletten, FreeCAD (gratis) en optionele CAM-koppelingen.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button className="btn" onClick={load}>Herladen</button>
          <select
            className="sel-input text-xs"
            value=""
            aria-label="Voeg CNC machine-preset toe"
            onChange={(e) => {
              if (e.target.value) addMachine(e.target.value)
            }}
          >
            <option value="">+ Voeg CNC-preset toe…</option>
            {Object.entries(CNC_PRESETS).map(([k, v]) => (
              <option key={k} value={k}>{v.name}</option>
            ))}
          </select>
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
                  <option value="iso_gcode">ISO G-code (GRBL / LinuxCNC / Fanuc / Haas)</option>
                  <option value="heidenhain_klartext">Heidenhain Klartext (.h)</option>
                </select>
                <select
                  className="sel-input w-24 font-mono text-xs"
                  aria-label="Bestandsextensie"
                  value={m.file_extension}
                  onChange={(e) => upd(i, { file_extension: e.target.value as MachineProfile['file_extension'] })}
                >
                  <option value=".nc">.nc</option>
                  <option value=".ngc">.ngc</option>
                  <option value=".gcode">.gcode</option>
                  <option value=".h">.h</option>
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
  const [filaments, setFilaments] = useState<FilamentProfile[]>([])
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
    api
      .getFilaments()
      .then((lib) => setFilaments(lib.filaments))
      .catch(() => setFilaments([]))
  }

  useEffect(() => {
    load()
  }, [])

  const upd = (i: number, patch: Partial<PrinterProfile>) => {
    if (!profiles) return
    setProfiles(profiles.map((p, j) => (j === i ? { ...p, ...patch } : p)))
  }

  const updFil = (i: number, patch: Partial<FilamentProfile>) => {
    setFilaments(filaments.map((f, j) => (j === i ? { ...f, ...patch } : f)))
  }

  const addPrinter = (presetKey?: string) => {
    if (!profiles) return
    const preset = (presetKey && PRINTER_PRESETS[presetKey]) || PRINTER_PRESETS.generic_250
    const baseId = presetKey || `fdm_printer_${profiles.length + 1}`
    let uid = baseId
    let n = 2
    while (profiles.some((p) => p.id === uid)) {
      uid = `${baseId}_${n++}`
    }
    setProfiles([...profiles, { id: uid, ...preset, supported_nozzles_mm: [...preset.supported_nozzles_mm] }])
  }

  const addFilament = () => {
    setFilaments([
      ...filaments,
      {
        id: `filament_${filaments.length + 1}`,
        name: 'Eigen Filament',
        polymer: 'PETG',
        density_g_cm3: 1.25,
        cost_eur_kg: 25.0,
        nozzle_temp_c: 235,
        bed_temp_c: 80,
        requires_enclosure: false,
        shrinkage_pct: 0.3,
        max_overhang_deg: 45,
        note: '',
      },
    ])
  }

  const save = async () => {
    if (!profiles) return
    setBusy(true)
    setMsg(null)
    try {
      const savedP = await api.putPrinters({ schema_version: '1.0', profiles })
      setProfiles(savedP.profiles)
      if (filaments.length > 0) {
        const savedF = await api.putFilaments({ schema_version: '1.0', filaments })
        setFilaments(savedF.filaments)
      }
      setMsg({
        ok: true,
        text: `${savedP.profiles.length} 3D-printer(s) en ${filaments.length} filament(en) opgeslagen.`,
      })
    } catch (e) {
      setMsg({ ok: false, text: validationLines(e).join(' · ') })
    } finally {
      setBusy(false)
    }
  }

  if (profiles === null) return <p className="text-sm text-slate-500">3D-printers laden…</p>

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-slate-100">Additief · 3D-Printers &amp; Filamenten</h2>
          <p className="text-xs text-slate-400">
            Merkoafhankelijk: stel elke FDM-printer in (Generic, Voron/Klipper, Bambu LAN, Prusa, Creality…) met Moonraker, OctoPrint, PrusaLink of Bambu Lab LAN (FTPS/MQTT).
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button className="btn" onClick={() => navigate('/printers')}>Open 3D-Printer Manager</button>
          <button className="btn" onClick={load}>Herladen</button>
          <select
            className="sel-input text-xs"
            value=""
            aria-label="Voeg 3D-printer preset toe"
            onChange={(e) => {
              if (e.target.value) addPrinter(e.target.value)
            }}
          >
            <option value="">+ Voeg printer-preset toe…</option>
            {Object.entries(PRINTER_PRESETS).map(([k, v]) => (
              <option key={k} value={k}>{v.name}</option>
            ))}
          </select>
          <button className="btn btn-primary" disabled={busy} onClick={() => void save()}>
            {busy ? 'Opslaan…' : 'Alles opslaan'}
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
          <section key={`${p.id}-${i}`} className="panel space-y-2.5 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <input className="txt-input w-44 font-mono text-xs" value={p.id} onChange={(e) => upd(i, { id: e.target.value })} placeholder="id" />
                <input className="txt-input w-64 font-semibold" value={p.name} onChange={(e) => upd(i, { name: e.target.value })} placeholder="Naam" />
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
              <label className="block"><span className="field-label">Netwerkprotocol</span>
                <select className="sel-input w-full text-xs" value={p.network_protocol || 'none'} onChange={(e) => upd(i, { network_protocol: e.target.value as PrinterNetworkProtocol })}>
                  <option value="none">Geen (handmatig / SD / USB)</option>
                  <option value="moonraker">Moonraker / Klipper</option>
                  <option value="octoprint">OctoPrint</option>
                  <option value="prusalink">PrusaLink</option>
                  <option value="bambu_lan">Bambu Lab LAN (FTPS / MQTT)</option>
                </select></label>
              <label className="col-span-2 block">
                <span className="field-label">
                  {p.network_protocol === 'bambu_lan' ? 'Printer LAN IP-adres (bv. 192.168.1.50)' : 'Netwerk URL (bv. http://192.168.1.50)'}
                </span>
                <input className="txt-input w-full text-xs" value={p.network_url || p.prusalink_url || ''} onChange={(e) => upd(i, { network_url: e.target.value })} placeholder={p.network_protocol === 'bambu_lan' ? '192.168.1.50' : 'http://192.168.1.x'} />
              </label>
              <label className="block">
                <span className="field-label">{p.network_protocol === 'bambu_lan' ? 'Access Code env-var' : 'API-key env-var'}</span>
                <input className="txt-input w-full font-mono text-xs" value={p.network_api_key_env || p.prusalink_api_key_env || ''} onChange={(e) => upd(i, { network_api_key_env: e.target.value })} placeholder={p.network_protocol === 'bambu_lan' ? 'BAMBU_ACCESS_CODE' : 'PRINTER_API_KEY'} />
              </label>
              {p.network_protocol === 'bambu_lan' && (
                <label className="col-span-2 block"><span className="field-label">Bambu Serienummer (voor LAN MQTT)</span>
                  <input className="txt-input w-full font-mono text-xs" value={p.bambu_serial || ''} onChange={(e) => upd(i, { bambu_serial: e.target.value })} placeholder="01P00A3B1200123" /></label>
              )}
              <label className="col-span-2 block"><span className="field-label">Webcam snapshot URL (optioneel)</span>
                <input className="txt-input w-full text-xs" value={p.camera_url || ''} onChange={(e) => upd(i, { camera_url: e.target.value })} placeholder="Automatisch voor Moonraker/OctoPrint/PrusaLink" /></label>
              <label className="col-span-2 block"><span className="field-label">Web-UI URL (Mainsail / Fluidd / OctoPrint)</span>
                <input className="txt-input w-full text-xs" value={p.web_ui_url || ''} onChange={(e) => upd(i, { web_ui_url: e.target.value })} placeholder="Standaard gelijk aan Netwerk URL" /></label>
            </div>

            <div className="flex flex-wrap gap-4 text-xs text-slate-300">
              <label className="flex items-center gap-1.5">
                <input type="checkbox" className="accent-sky-500" checked={p.enclosed} onChange={(e) => upd(i, { enclosed: e.target.checked })} />
                Gesloten behuizing (ASA / ABS / PC)
              </label>
              <label className="flex items-center gap-1.5">
                <input type="checkbox" className="accent-sky-500" checked={p.input_shaper} onChange={(e) => upd(i, { input_shaper: e.target.checked })} />
                Input Shaper / High-Speed
              </label>
            </div>
          </section>
        ))}
      </div>

      {/* Editable Filaments Table */}
      <section className="panel space-y-2.5 p-3">
        <div className="flex items-center justify-between">
          <div>
            <h3 className="text-sm font-semibold text-slate-100">Filamenten (data/config/filaments.json)</h3>
            <p className="text-xs text-slate-400">Pas spoelprijzen (€/kg), temperaturen en dichtheid aan naar je eigen voorraad.</p>
          </div>
          <button className="btn text-xs" onClick={addFilament}>+ Filament</button>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[700px] text-left text-xs">
            <thead>
              <tr className="border-b border-slate-800 text-slate-400">
                <th className="py-1 pr-2">Naam</th>
                <th className="py-1 pr-2">Polymeer</th>
                <th className="py-1 pr-2">€/kg</th>
                <th className="py-1 pr-2">g/cm³</th>
                <th className="py-1 pr-2">Nozzle °C</th>
                <th className="py-1 pr-2">Bed °C</th>
                <th className="py-1 pr-2">Behuizing</th>
                <th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60">
              {filaments.map((f, i) => (
                <tr key={`${f.id}-${i}`}>
                  <td className="py-1 pr-2"><input className="txt-input w-40 text-xs" value={f.name} onChange={(e) => updFil(i, { name: e.target.value })} /></td>
                  <td className="py-1 pr-2"><input className="txt-input w-20 font-mono text-xs" value={f.polymer} onChange={(e) => updFil(i, { polymer: e.target.value })} /></td>
                  <td className="py-1 pr-2"><input type="number" step={0.5} className="num-input w-20" value={f.cost_eur_kg} onChange={(e) => updFil(i, { cost_eur_kg: Number(e.target.value) || 0 })} /></td>
                  <td className="py-1 pr-2"><input type="number" step={0.01} className="num-input w-20" value={f.density_g_cm3} onChange={(e) => updFil(i, { density_g_cm3: Number(e.target.value) || 1.2 })} /></td>
                  <td className="py-1 pr-2"><input type="number" className="num-input w-20" value={f.nozzle_temp_c} onChange={(e) => updFil(i, { nozzle_temp_c: Number(e.target.value) || 210 })} /></td>
                  <td className="py-1 pr-2"><input type="number" className="num-input w-20" value={f.bed_temp_c} onChange={(e) => updFil(i, { bed_temp_c: Number(e.target.value) || 60 })} /></td>
                  <td className="py-1 pr-2"><input type="checkbox" className="accent-sky-500" checked={f.requires_enclosure} onChange={(e) => updFil(i, { requires_enclosure: e.target.checked })} /></td>
                  <td className="py-1 text-right"><button className="btn btn-danger !px-2 !py-0.5 text-[11px]" onClick={() => setFilaments(filaments.filter((_, j) => j !== i))}>✕</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
