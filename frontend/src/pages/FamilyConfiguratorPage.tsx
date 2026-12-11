import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  type EtrtoBoltPreset,
  type FamiliesCatalogResponse,
  type FamilyBuildResponse,
  type FamilyId,
  type FamilyIntakeResult,
  type FamilyValidateResponse,
} from '../api/client'
import { PageHeader } from '../components/BatchDashboard'
import FemStressOverlay, { FEM_MANDATORY_DISCLAIMER_TEXT } from '../components/FemStressOverlay'
import Step3DViewer from '../components/Step3DViewer'
import { navigate } from '../router'

interface FieldDef {
  key: string
  label: string
  unit?: string
  type: 'number' | 'integer' | 'select' | 'text'
  min?: number
  max?: number
  step?: number
  options?: { value: string | number; label: string }[]
}

const SAMPLE_PROMPTS: Record<FamilyId, string> = {
  precision_flange_hub:
    'Precisie lagerhuis flens Ø180 mm in AlMgSi1 (6082-T6), lagerzitting Ø62 H7, flensdikte 18 mm, totale hoogte 45 mm, naafdiameter 95 mm, 6x Ø10.5 PCD 140.',
  monoblock_wheel:
    'Klant vraagt een 19x8.5J gesmede 10-spaaks concave velg in 6061-T6 voor Audi RS3: 5x112, ET42, naaf 57.1, 60 graden conisch.',
  open_impeller:
    'Centrifugaal open waaier Ø160 mm in 6082-T6 met asboring Ø25, 7 schoepen, 28 graden sweep, toerental 8000 RPM.',
  involute_gear_spline:
    'Recht tandwiel moduul 2, z=24 tanden in 42CrMo4, breedte 20 mm, asboring Ø16 H7 met DIN 6885 spiebaan 5×2.3 (of DIN 5480 spline α=30°).',
}

export default function FamilyConfiguratorPage() {
  const [catalog, setCatalog] = useState<FamiliesCatalogResponse | null>(null)
  const [familyId, setFamilyId] = useState<FamilyId>('monoblock_wheel')
  const [params, setParams] = useState<Record<string, unknown>>({})
  const [missingParams, setMissingParams] = useState<Set<string>>(new Set())
  const [intakeText, setIntakeText] = useState(SAMPLE_PROMPTS.monoblock_wheel)
  const [intakeFile, setIntakeFile] = useState<File | null>(null)
  const [intakeResult, setIntakeResult] = useState<FamilyIntakeResult | null>(null)
  const [intakeBusy, setIntakeBusy] = useState(false)

  const [validation, setValidation] = useState<FamilyValidateResponse | null>(null)
  const [buildBusy, setBuildBusy] = useState(false)
  const [buildResult, setBuildResult] = useState<FamilyBuildResponse | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [stressOverlayOn, setStressOverlayOn] = useState(false)
  const [stressGlbUrl, setStressGlbUrl] = useState<string | null>(null)
  const validateTimer = useRef<number | undefined>(undefined)

  useEffect(() => {
    api
      .listFamilies()
      .then((cat) => {
        setCatalog(cat)
        const def = cat.families.find((f) => f.family_id === 'monoblock_wheel') ?? cat.families[0]
        if (def) {
          setFamilyId(def.family_id)
          setParams({ ...def.default_params })
          setIntakeText(SAMPLE_PROMPTS[def.family_id])
        }
      })
      .catch((e: Error) => setError(e.message))
  }, [])

  const selectFamily = (fid: FamilyId) => {
    setFamilyId(fid)
    setMissingParams(new Set())
    setIntakeResult(null)
    setBuildResult(null)
    setStressOverlayOn(false)
    setStressGlbUrl(null)
    setError(null)
    setIntakeText(SAMPLE_PROMPTS[fid])
    const fam = catalog?.families.find((f) => f.family_id === fid)
    if (fam) setParams({ ...fam.default_params })
  }

  // Debounced live invariant + <10 ms analytical stress validation while editing
  const runLiveValidate = useCallback(
    (fid: FamilyId, nextParams: Record<string, unknown>) => {
      window.clearTimeout(validateTimer.current)
      validateTimer.current = window.setTimeout(() => {
        if (Object.keys(nextParams).length === 0) return
        api
          .validateFamilyParams(fid, nextParams)
          .then((res) => {
            setValidation(res)
          })
          .catch(() => undefined)
      }, 140)
    },
    [],
  )

  useEffect(() => {
    if (Object.keys(params).length > 0) {
      runLiveValidate(familyId, params)
    }
  }, [familyId, params, runLiveValidate])

  const updateField = (key: string, value: unknown) => {
    setParams((prev) => ({ ...prev, [key]: value }))
    setMissingParams((prev) => {
      if (!prev.has(key)) return prev
      const next = new Set(prev)
      next.delete(key)
      return next
    })
  }

  const applyBoltPreset = (preset: EtrtoBoltPreset) => {
    setParams((prev) => ({
      ...prev,
      lug_count: preset.lug_count,
      pcd_mm: preset.pcd_mm,
      centerbore_mm: preset.centerbore_mm,
      lug_seat: preset.lug_seat,
    }))
  }

  const onIntake = async () => {
    if (!intakeText.trim() && !intakeFile) return
    setIntakeBusy(true)
    setError(null)
    try {
      const res = await api.intakeFamilyParams(familyId, intakeText, intakeFile)
      setIntakeResult(res)
      const fam = catalog?.families.find((f) => f.family_id === familyId)
      const merged: Record<string, unknown> = {
        ...(fam?.default_params ?? {}),
        ...res.applied_defaults,
        ...res.extracted_params,
      }
      setParams(merged)
      setMissingParams(new Set(res.missing_params))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setIntakeBusy(false)
    }
  }

  const onBuild = async () => {
    setBuildBusy(true)
    setError(null)
    try {
      const res = await api.buildFamilyPart(familyId, params)
      setBuildResult(res)
      setStressOverlayOn(false)
      setStressGlbUrl(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBuildBusy(false)
    }
  }

  const materialOptions = useMemo(() => {
    const mats = Object.keys(catalog?.etrto_profiles.fem_materials ?? {})
    return (mats.length ? mats : ['AlSi1MgMn (6061-T6)', 'AlMgSi1 (6082-T6)', 'AlZn5.5MgCu (7075-T6)', '42CrMo4']).map(
      (m) => ({ value: m, label: m }),
    )
  }, [catalog])

  const fields = useMemo<FieldDef[]>(() => {
    if (familyId === 'precision_flange_hub') {
      return [
        { key: 'part_name', label: 'Onderdeelnaam', type: 'text' },
        { key: 'material', label: 'Materiaal', type: 'select', options: materialOptions },
        { key: 'outer_diameter_mm', label: 'Flens OD', unit: 'mm', type: 'number', min: 40, max: 600, step: 1 },
        { key: 'flange_thickness_mm', label: 'Flensdikte', unit: 'mm', type: 'number', min: 5, max: 120, step: 1 },
        { key: 'hub_od_mm', label: 'Naaf OD', unit: 'mm', type: 'number', min: 20, max: 400, step: 1 },
        { key: 'total_height_mm', label: 'Totale hoogte', unit: 'mm', type: 'number', min: 10, max: 250, step: 1 },
        { key: 'bore_diameter_mm', label: 'Pasboring (H7)', unit: 'mm', type: 'number', min: 6, max: 350, step: 0.5 },
        { key: 'pilot_spigot_od_mm', label: 'Centreerkraag OD (opt.)', unit: 'mm', type: 'number', min: 0, max: 350, step: 1 },
        { key: 'pilot_spigot_height_mm', label: 'Centreerkraag hoogte', unit: 'mm', type: 'number', min: 0, max: 30, step: 0.5 },
        { key: 'bolt_count', label: 'Aantal boutgaten', type: 'integer', min: 3, max: 24, step: 1 },
        { key: 'pcd_mm', label: 'Steekcirkel (PCD)', unit: 'mm', type: 'number', min: 25, max: 560, step: 1 },
        { key: 'bolt_hole_diam_mm', label: 'Boutgat diameter', unit: 'mm', type: 'number', min: 3, max: 36, step: 0.5 },
        { key: 'hub_root_fillet_mm', label: 'Naaf-fillet', unit: 'mm', type: 'number', min: 0, max: 15, step: 0.5 },
        { key: 'axial_load_n', label: 'Axiale belasting (FEM)', unit: 'N', type: 'number', min: 0, max: 100000, step: 500 },
      ]
    }
    if (familyId === 'monoblock_wheel') {
      return [
        { key: 'part_name', label: 'Onderdeelnaam', type: 'text' },
        { key: 'material', label: 'Materiaal', type: 'select', options: materialOptions },
        {
          key: 'construction',
          label: 'Constructie',
          type: 'select',
          options: [
            { value: 'monoblock', label: 'Monoblock (1-delig ETRTO)' },
            { value: 'center_only', label: 'Velghart (2-/3-delig)' },
          ],
        },
        {
          key: 'rim_diameter_inch',
          label: 'Velgdiameter',
          unit: 'inch',
          type: 'select',
          options: [17, 18, 19, 20, 21, 22].map((d) => ({ value: d, label: `${d}"` })),
        },
        { key: 'rim_width_j', label: 'Velgbreedte (J)', unit: 'J', type: 'number', min: 7.0, max: 12.0, step: 0.5 },
        { key: 'offset_et_mm', label: 'Inbouwdiepte (ET)', unit: 'mm', type: 'number', min: -40, max: 85, step: 1 },
        { key: 'lug_count', label: 'Aantal wielbouten', type: 'integer', min: 4, max: 8, step: 1 },
        { key: 'pcd_mm', label: 'Steekcirkel (PCD)', unit: 'mm', type: 'number', min: 95, max: 165.1, step: 0.1 },
        { key: 'centerbore_mm', label: 'Naafgat (CB H7)', unit: 'mm', type: 'number', min: 50, max: 115, step: 0.1 },
        {
          key: 'lug_seat',
          label: 'Boutzitting',
          type: 'select',
          options: [
            { value: 'cone_60', label: '60° Conisch' },
            { value: 'ball_r13', label: 'Bolconisch R13 (VAG)' },
            { value: 'ball_r14', label: 'Bolconisch R14 (Porsche)' },
            { value: 'flat', label: 'Vlak' },
          ],
        },
        {
          key: 'spoke_style',
          label: 'Spaakstijl',
          type: 'select',
          options: [
            { value: 'concave_tapered', label: 'Concave Tapered' },
            { value: 'straight', label: 'Recht (Straight)' },
            { value: 'split_y', label: 'Split-Y (Mesh)' },
          ],
        },
        { key: 'spoke_count', label: 'Aantal spaken', type: 'integer', min: 5, max: 20, step: 1 },
        { key: 'spoke_width_root_mm', label: 'Spaakbreedte (naaf)', unit: 'mm', type: 'number', min: 10, max: 60, step: 1 },
        { key: 'spoke_width_tip_mm', label: 'Spaakbreedte (rand)', unit: 'mm', type: 'number', min: 8, max: 55, step: 1 },
        { key: 'spoke_thickness_mm', label: 'Spaakdikte (axiaal)', unit: 'mm', type: 'number', min: 10, max: 45, step: 1 },
        { key: 'hub_od_mm', label: 'Naafpad OD', unit: 'mm', type: 'number', min: 120, max: 220, step: 1 },
        { key: 'barrel_wall_mm', label: 'Velgton wanddikte', unit: 'mm', type: 'number', min: 4.5, max: 12, step: 0.5 },
        { key: 'brake_caliper_clearance_radius_mm', label: 'Remklauw vrijloop R', unit: 'mm', type: 'number', min: 140, max: 250, step: 1 },
        { key: 'max_wheel_load_kg', label: 'Max. wiellast (FEM)', unit: 'kg', type: 'number', min: 350, max: 1500, step: 25 },
      ]
    }
    if (familyId === 'involute_gear_spline') {
      return [
        { key: 'part_name', label: 'Onderdeelnaam', type: 'text' },
        { key: 'material', label: 'Materiaal', type: 'select', options: materialOptions },
        {
          key: 'kind',
          label: 'Type vertanding',
          type: 'select',
          options: [
            { value: 'spur_gear', label: 'Recht evolvente tandwiel (DIN 867 / 3960)' },
            { value: 'din5480_external_spline', label: 'DIN 5480 uitwendige spline (α=30°)' },
          ],
        },
        { key: 'module_mm', label: 'Moduul m', unit: 'mm', type: 'number', min: 0.5, max: 12, step: 0.25 },
        { key: 'teeth_count', label: 'Aantal tanden z', type: 'integer', min: 8, max: 120, step: 1 },
        { key: 'pressure_angle_deg', label: 'Drukhoek α', unit: '°', type: 'number', min: 14.5, max: 37.5, step: 0.5 },
        { key: 'profile_shift_x', label: 'Profielverschuiving x', type: 'number', min: -0.5, max: 0.8, step: 0.05 },
        { key: 'face_width_mm', label: 'Tandbreedte b', unit: 'mm', type: 'number', min: 3, max: 200, step: 1 },
        { key: 'bore_diameter_mm', label: 'Asboring Ø (0 = massief)', unit: 'mm', type: 'number', min: 0, max: 300, step: 0.5 },
        { key: 'hub_od_mm', label: 'Naaf OD (opt.)', unit: 'mm', type: 'number', min: 0, max: 400, step: 1 },
        { key: 'hub_extension_mm', label: 'Naaflengte extra (opt.)', unit: 'mm', type: 'number', min: 0, max: 100, step: 1 },
        { key: 'keyway_width_mm', label: 'Spiebaan DIN 6885 breedte', unit: 'mm', type: 'number', min: 0, max: 32, step: 0.5 },
        { key: 'keyway_depth_mm', label: 'Spiebaan diepte', unit: 'mm', type: 'number', min: 0, max: 15, step: 0.1 },
        { key: 'torque_nm', label: 'Ontwerpkoppel (Lewis FEM)', unit: 'Nm', type: 'number', min: 0, max: 50000, step: 10 },
      ]
    }
    return [
      { key: 'part_name', label: 'Onderdeelnaam', type: 'text' },
      { key: 'material', label: 'Materiaal', type: 'select', options: materialOptions },
      { key: 'outer_diameter_mm', label: 'Waaier OD', unit: 'mm', type: 'number', min: 50, max: 500, step: 1 },
      { key: 'hub_diameter_mm', label: 'Naafdiameter', unit: 'mm', type: 'number', min: 18, max: 250, step: 1 },
      { key: 'bore_diameter_mm', label: 'Asboring (H7)', unit: 'mm', type: 'number', min: 8, max: 150, step: 0.5 },
      { key: 'backplate_thickness_mm', label: 'Achterplaat dikte', unit: 'mm', type: 'number', min: 3, max: 40, step: 0.5 },
      { key: 'blade_height_mm', label: 'Schoephoogte', unit: 'mm', type: 'number', min: 5, max: 120, step: 1 },
      { key: 'blade_count', label: 'Aantal schoepen', type: 'integer', min: 3, max: 24, step: 1 },
      { key: 'blade_thickness_mm', label: 'Schoepdikte', unit: 'mm', type: 'number', min: 1.5, max: 20, step: 0.5 },
      { key: 'blade_sweep_angle_deg', label: 'Schoepkromming', unit: '°', type: 'number', min: 0, max: 55, step: 1 },
      { key: 'root_fillet_mm', label: 'Voet-fillet', unit: 'mm', type: 'number', min: 0.5, max: 10, step: 0.5 },
      { key: 'keyway_width_mm', label: 'Spiebaan breedte (opt.)', unit: 'mm', type: 'number', min: 0, max: 32, step: 0.5 },
      { key: 'keyway_depth_mm', label: 'Spiebaan diepte (opt.)', unit: 'mm', type: 'number', min: 0, max: 15, step: 0.1 },
      { key: 'operating_rpm', label: 'Ontwerptoerental (FEM)', unit: 'RPM', type: 'number', min: 500, max: 60000, step: 500 },
    ]
  }, [familyId, materialOptions])

  const inv = validation?.invariants
  const previewFem = validation?.analytical_preview
  const isValid = inv?.is_valid ?? true
  const activeGlbUrl = stressOverlayOn && stressGlbUrl ? stressGlbUrl : buildResult?.glb_url

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Productfamilies (v5.0)"
        subtitle="Deterministische build123d CAD-generatoren · Invariants First · Lokale FEM Pre-Check"
      />

      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto p-3">
        {/* Family selector strip */}
        <div className="mb-3 flex flex-wrap items-center gap-2">
          {(catalog?.families ?? []).map((fam) => (
            <button
              key={fam.family_id}
              onClick={() => selectFamily(fam.family_id)}
              className={`rounded-lg border px-3 py-2 text-left transition ${
                familyId === fam.family_id
                  ? 'border-sky-500 bg-sky-950/50 text-sky-100'
                  : 'border-slate-800 bg-slate-900/60 text-slate-300 hover:border-slate-700'
              }`}
            >
              <div className="text-xs font-semibold">{fam.display_name}</div>
              <div className="mt-0.5 max-w-xs truncate text-xs text-slate-400">{fam.description}</div>
            </button>
          ))}
        </div>

        <div className="grid gap-3 xl:grid-cols-12">
          {/* LEFT COLUMN: AI Intake + Parametric Editor + Live Invariants */}
          <div className="flex flex-col gap-3 xl:col-span-5">
            {/* AI Parameter Intake (ZERO-AI CAD CODE) */}
            <section className="panel space-y-2 p-3">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
                  AI Parameter-Intake (Zero-AI CAD)
                </h2>
                {intakeResult && (
                  <span className="rounded-full border border-sky-700 bg-sky-950/60 px-2 py-0.5 font-mono text-xs text-sky-200">
                    Zekerheid {Math.round(intakeResult.confidence * 100)}%
                  </span>
                )}
              </div>
              <textarea
                rows={3}
                value={intakeText}
                onChange={(e) => setIntakeText(e.target.value)}
                placeholder="Plak hier een klantmail of specificatie..."
                className="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
              />
              <div className="flex flex-wrap items-center gap-2">
                <button className="btn btn-primary" disabled={intakeBusy} onClick={() => void onIntake()}>
                  {intakeBusy ? 'Analyseren…' : '✨ Extraheer parameters'}
                </button>
                <label className="btn cursor-pointer text-xs">
                  {intakeFile ? `Schets: ${intakeFile.name}` : '+ Ruwe schets (opt.)'}
                  <input
                    type="file"
                    accept="image/*,.pdf"
                    className="hidden"
                    onChange={(e) => setIntakeFile(e.target.files?.[0] ?? null)}
                  />
                </label>
              </div>
              {intakeResult && intakeResult.missing_params.length > 0 && (
                <div className="rounded border border-amber-600/70 bg-amber-950/30 px-2.5 py-1.5 text-xs text-amber-200">
                  <strong>Ontbrekende velden (oranje gemarkeerd):</strong> {intakeResult.missing_params.join(', ')}. Controleer of pas aan vóór genereren.
                </div>
              )}
            </section>

            {/* ETRTO Quick Bolt Presets (for Monoblock Wheel) */}
            {familyId === 'monoblock_wheel' && catalog?.etrto_profiles.common_bolt_presets && (
              <section className="panel p-3">
                <div className="mb-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
                  ETRTO Steekcirkel Presets
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(catalog.etrto_profiles.common_bolt_presets).map(([name, preset]) => (
                    <button
                      key={name}
                      className="btn text-xs"
                      onClick={() => applyBoltPreset(preset)}
                    >
                      {name.replace(/_/g, ' ')}
                    </button>
                  ))}
                </div>
              </section>
            )}

            {/* Parameter Grid */}
            <section className="panel space-y-3 p-3">
              <div className="flex items-center justify-between">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
                  Parametrische Afmetingen
                </h2>
                {previewFem && (
                  <span
                    className={`rounded-full border px-2 py-0.5 font-mono text-xs ${
                      previewFem.verdict === 'PASS'
                        ? 'border-emerald-700 text-emerald-300'
                        : previewFem.verdict === 'WARN'
                          ? 'border-amber-600 text-amber-200'
                          : 'border-rose-700 text-rose-300'
                    }`}
                  >
                    Live FEM: {previewFem.verdict} (SF {previewFem.min_safety_factor.toFixed(2)})
                  </span>
                )}
              </div>

              <div className="grid grid-cols-2 gap-2">
                {fields.map((f) => {
                  const raw = params[f.key]
                  const isMissing = missingParams.has(f.key)
                  const fieldErr = inv?.violations.find((v) => v.field === f.key && v.severity === 'ERROR')
                  const borderCls = fieldErr
                    ? 'border-rose-600 bg-rose-950/30'
                    : isMissing
                      ? 'border-amber-500 bg-amber-950/30'
                      : 'border-slate-700 bg-slate-950'

                  return (
                    <label key={f.key} className="flex flex-col gap-0.5 text-xs">
                      <span className="flex items-center justify-between text-slate-300">
                        <span>
                          {f.label}
                          {f.unit ? ` (${f.unit})` : ''}
                        </span>
                        {isMissing && <span className="text-xs font-semibold text-amber-400">controleer</span>}
                      </span>
                      {f.type === 'select' ? (
                        <select
                          value={raw === undefined || raw === null ? '' : String(raw)}
                          onChange={(e) => {
                            const v = e.target.value
                            const num = Number(v)
                            updateField(f.key, !Number.isNaN(num) && f.options?.some((o) => typeof o.value === 'number') ? num : v)
                          }}
                          className={`rounded border px-2 py-1 text-xs text-slate-100 ${borderCls}`}
                        >
                          {(f.options ?? []).map((o) => (
                            <option key={String(o.value)} value={String(o.value)}>
                              {o.label}
                            </option>
                          ))}
                        </select>
                      ) : f.type === 'text' ? (
                        <input
                          type="text"
                          value={String(raw ?? '')}
                          onChange={(e) => updateField(f.key, e.target.value)}
                          className={`rounded border px-2 py-1 text-xs text-slate-100 ${borderCls}`}
                        />
                      ) : (
                        <input
                          type="number"
                          min={f.min}
                          max={f.max}
                          step={f.step ?? 1}
                          value={raw === undefined || raw === null ? '' : Number(raw)}
                          onChange={(e) => {
                            const txt = e.target.value
                            if (txt === '') {
                              updateField(f.key, null)
                              return
                            }
                            const n = f.type === 'integer' ? parseInt(txt, 10) : parseFloat(txt)
                            if (!Number.isNaN(n)) updateField(f.key, n)
                          }}
                          className={`rounded border px-2 py-1 font-mono text-xs text-slate-100 ${borderCls}`}
                        />
                      )}
                    </label>
                  )
                })}
              </div>

              {/* Live Engineering Invariants Status */}
              {inv && (
                <div className="space-y-1.5 border-t border-slate-800 pt-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className={inv.is_valid ? 'font-semibold text-emerald-300' : 'font-semibold text-rose-300'}>
                      {inv.is_valid
                        ? '✓ Alle geometrische invariants geldig'
                        : `✕ ${inv.violations.filter((v) => v.severity === 'ERROR').length} invariant-fout(en) — bouw geblokkeerd`}
                    </span>
                    <div className="flex flex-wrap gap-1.5 font-mono text-xs text-slate-400">
                      {Object.entries(inv.derived_dimensions).map(([k, v]) => (
                        <span key={k} className="rounded bg-slate-900 px-1.5 py-0.5">
                          {k.replace(/_mm$/, '')}: {v} mm
                        </span>
                      ))}
                    </div>
                  </div>
                  {inv.violations.map((v, i) => (
                    <div
                      key={`${v.code}-${i}`}
                      className={`rounded border px-2.5 py-1.5 text-xs ${
                        v.severity === 'ERROR'
                          ? 'border-rose-700 bg-rose-950/40 text-rose-200'
                          : 'border-amber-700 bg-amber-950/30 text-amber-200'
                      }`}
                    >
                      <div className="font-semibold">
                        [{v.code}] {v.message}
                      </div>
                      {v.suggested_fix && <div className="mt-0.5 text-xs opacity-90">Tip: {v.suggested_fix}</div>}
                    </div>
                  ))}
                </div>
              )}

              {error && (
                <div className="rounded border border-rose-700 bg-rose-950/50 px-2.5 py-2 text-xs text-rose-200">
                  {error}
                </div>
              )}

              <button
                className="btn btn-primary w-full justify-center py-2 text-sm font-semibold"
                disabled={buildBusy || !isValid}
                onClick={() => void onBuild()}
              >
                {buildBusy
                  ? 'Waterdichte STEP + XCAF + Offerte compileren…'
                  : !isValid
                    ? 'Los eerst invariant-fouten op (HTTP 422 beveiliging)'
                    : '⚙ Bouw 3D STEP + XCAF + QC + Multi-Setup'}
              </button>
            </section>
          </div>

          {/* RIGHT COLUMN: Live 3D Viewer + Build Results + FEM Stress Overlay */}
          <div className="flex flex-col gap-3 xl:col-span-7">
            <div className="h-[52vh] min-h-[340px]">
              <Step3DViewer
                glbUrl={activeGlbUrl}
                bboxMax={buildResult?.build.bbox_mm}
                keepMaterials={stressOverlayOn && !!stressGlbUrl}
                hideOrtho
              />
            </div>

            {buildResult ? (
              <>
                <section className="panel flex flex-wrap items-center justify-between gap-3 p-3">
                  <div className="space-y-0.5 text-xs">
                    <div className="font-semibold text-emerald-300">
                      ✓ Waterdichte B-Rep STEP gereed ({buildResult.build.bbox_mm.map((n) => n.toFixed(1)).join(' × ')} mm)
                    </div>
                    <div className="text-slate-400">
                      Volume {(buildResult.build.volume_mm3 / 1000).toFixed(1)} cm³ · Route{' '}
                      <span className="font-mono text-sky-300">{buildResult.build.recommended_route}</span> ·{' '}
                      {buildResult.qc_items_count} EN ISO 286 QC-punten
                      {buildResult.quote_v2 && (
                        <>
                          {' '}
                          · Offerte 1 st: <strong className="text-slate-100">€{buildResult.quote_v2.unit_price_qty1_eur.toFixed(2)}</strong>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <a className="btn" href={buildResult.step_url} download>
                      Download STEP (XCAF)
                    </a>
                    <button
                      className="btn btn-primary"
                      onClick={() => navigate(`/#job=${buildResult.job_id}`)}
                    >
                      Open volledige job (CAM / Multi-Setup / QC) →
                    </button>
                  </div>
                </section>

                <FemStressOverlay
                  jobId={buildResult.job_id}
                  initialReport={buildResult.fem_precheck}
                  initialEngines={catalog?.fem_engines ?? null}
                  showStressOverlay={stressOverlayOn}
                  onToggleStressOverlay={(active, url) => {
                    setStressOverlayOn(active)
                    setStressGlbUrl(url)
                  }}
                />
              </>
            ) : (
              <section className="panel space-y-2 p-3 text-xs text-slate-300">
                <div className="font-semibold text-slate-200">
                  Live Analytische Voorfilter ({previewFem?.material ?? String(params.material ?? '')})
                </div>
                {previewFem ? (
                  <div className="grid grid-cols-3 gap-2 font-mono text-xs">
                    <div className="rounded border border-slate-800 bg-slate-900/70 p-2">
                      <div className="text-xs text-slate-400">Max Von Mises</div>
                      <div className="text-sm font-semibold text-slate-100">{previewFem.max_von_mises_mpa.toFixed(1)} MPa</div>
                    </div>
                    <div className="rounded border border-slate-800 bg-slate-900/70 p-2">
                      <div className="text-xs text-slate-400">Veiligheidsfactor</div>
                      <div className="text-sm font-semibold text-emerald-300">
                        {previewFem.min_safety_factor.toFixed(2)} (≥ {previewFem.required_safety_factor.toFixed(1)})
                      </div>
                    </div>
                    <div className="rounded border border-slate-800 bg-slate-900/70 p-2">
                      <div className="text-xs text-slate-400">Max Vervorming</div>
                      <div className="text-sm font-semibold text-slate-100">{previewFem.max_displacement_mm.toFixed(3)} mm</div>
                    </div>
                  </div>
                ) : (
                  <p className="text-slate-400">Pas parameters aan en klik op &ldquo;Bouw 3D STEP&rdquo; om het model te genereren.</p>
                )}
                <div className="rounded border border-amber-600/80 bg-amber-950/35 px-2.5 py-1.5 text-xs text-amber-100">
                  <strong>⚠ Disclaimer:</strong> {previewFem?.disclaimer || FEM_MANDATORY_DISCLAIMER_TEXT}
                </div>
              </section>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
