import { PageHeader } from '../components/BatchDashboard'
import SystemHealthPanel from '../components/SystemHealthPanel'
import { navigate } from '../router'

/** Dedicated live system health & version dashboard (/health), reachable from the top-right status indicators. */
export default function HealthPage() {
  return (
    <div className="flex h-full flex-col">
      <PageHeader title="Systeemstatus" subtitle="Verplichte kernservices & optionele werkplaatskoppelingen" />
      <div className="flex flex-wrap gap-1.5 border-b border-slate-800 px-3 py-2">
        <button type="button" className="btn" onClick={() => navigate('/printers')}>3D-Printers</button>
        <button type="button" className="btn" onClick={() => navigate('/tools')}>Gereedschap</button>
        <button type="button" className="btn" onClick={() => navigate('/settings/machines')}>Instellingen</button>
      </div>
      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto p-4">
        <SystemHealthPanel />
      </div>
    </div>
  )
}
