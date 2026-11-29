import { useEffect, useState } from 'react'
import { api } from '../api/client'
import { navigate } from '../router'
import type { JobDetail } from '../types/partSpec'
import SaveTemplateModal from './SaveTemplateModal'
import SoftjawModal from './SoftjawModal'

/** v2.0 job actions: Op 2 softjaws, quote calculator and "compare with previous rev" (same part number). */
export default function V2Actions({ job, running, softjawsOpen, setSoftjawsOpen, full = false, hostSoftjawModal = true }: {
  job: JobDetail
  running: boolean
  softjawsOpen: boolean
  setSoftjawsOpen: (open: boolean) => void
  full?: boolean
  /** false: the caller renders the softjaw dialog itself (e.g. outside a dropdown menu) */
  hostSoftjawModal?: boolean
}) {
  const [previous, setPrevious] = useState<{ id: string; rev: string | null } | null>(null)
  const [saveTpl, setSaveTpl] = useState(false)
  const built = !!job.artifacts['model.step'] && job.status === 'ready'

  useEffect(() => {
    setPrevious(null)
    if (!job.part_number) return
    api.partRevisions(job.part_number).then((r) => {
      const order = r.by_revision
      const i = order.indexOf(job.job_id)
      const prevId = i > 0 ? order[i - 1] : null
      const prev = r.revisions.find((x) => x.job_id === prevId && x.current_version > 0)
      setPrevious(prev ? { id: prev.job_id, rev: prev.revision } : null)
    }).catch(() => undefined)
  }, [job.job_id, job.part_number, job.revision])

  if (!built) return null
  const cls = `btn ${full ? 'w-full' : ''}`
  return (
    <>
      <button className={cls} disabled={running} onClick={() => setSoftjawsOpen(true)} title="Op 2: zachte bekken met dogbones (STEP)">
        Zachte bekken
      </button>
      <a className={cls} href={`/quote/${job.job_id}`} onClick={(e) => { e.preventDefault(); navigate(`/quote/${job.job_id}`) }}>
        Offerte
      </a>
      <a className={cls} href={`/jobs/${job.job_id}/qc`} onClick={(e) => { e.preventDefault(); navigate(`/jobs/${job.job_id}/qc`) }}
        title="EN ISO 286 Eindcontrole (QC) invoeren">
        QC
      </a>
      <a className={cls} href={`/api/jobs/${job.job_id}/export/erp.csv?version=${job.version}`} download
        title="Werkorder & zaagmaat exporteren als ERP CSV (;)">
        ERP CSV
      </a>
      <a className={cls} href={`/api/jobs/${job.job_id}/export/erp.json?version=${job.version}`} target="_blank" rel="noreferrer"
        title="Werkorder & BOM als ERP JSON">
        ERP JSON
      </a>
      {previous && (
        <a className={`${cls} border-violet-700 text-violet-200`} href={`/compare/${previous.id}/${job.job_id}`}
          onClick={(e) => { e.preventDefault(); navigate(`/compare/${previous.id}/${job.job_id}`) }}
          title="3D-verschil en gewijzigde features t.o.v. de vorige revisie van dit tekeningnummer">
          Vergelijk met rev {previous.rev ?? 'vorige'}
        </a>
      )}
      <button className={cls} onClick={() => setSaveTpl(true)} title="Deze job als herbruikbaar sjabloon met parameters">Als sjabloon</button>
      {saveTpl && job.part_spec && <SaveTemplateModal job={job} onClose={() => setSaveTpl(false)} />}
      {hostSoftjawModal && softjawsOpen && <SoftjawModal jobId={job.job_id} version={job.version} onClose={() => setSoftjawsOpen(false)} />}
    </>
  )
}
