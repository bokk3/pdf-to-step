import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import BatchDashboard from './components/BatchDashboard'
import ShopfloorView from './components/ShopfloorView'
import ToolLibraryPage from './components/ToolLibraryPage'
import QuoteCalculatorPage from './pages/QuoteCalculatorPage'
import RevisionDiffPage from './pages/RevisionDiffPage'
import SettingsPage from './pages/SettingsPage'
import TemplatesPage from './pages/TemplatesPage'
import AccuracyDashboardPage from './pages/AccuracyDashboardPage'
import KioskHome from './pages/KioskHome'
import QcInspectionPage from './pages/QcInspectionPage'
import FamilyConfiguratorPage from './pages/FamilyConfiguratorPage'
import HealthPage from './pages/HealthPage'
import PrinterManagerPage from './pages/PrinterManagerPage'
import { usePath } from './router'
import './index.css'
import { initTheme } from './lib/theme'

initTheme()

function Root() {
  const path = usePath()
  if (/^\/health\/?$/.test(path)) return <HealthPage />
  if (/^\/families\/?$/.test(path)) return <FamilyConfiguratorPage />
  if (/^\/printers\/?$/.test(path)) return <PrinterManagerPage />
  if (/^\/kiosk\/?$/.test(path)) return <KioskHome />
  const qc = path.match(/^\/jobs\/([a-f0-9]+)\/qc\/?$/)
  if (qc) return <QcInspectionPage jobId={qc[1]} />
  const shop = path.match(/^\/shopfloor\/([a-f0-9]+)\/?$/)
  if (shop) return <ShopfloorView jobId={shop[1]} />
  const batch = path.match(/^\/batches(?:\/(b[a-f0-9]+))?\/?$/)
  if (batch) return <BatchDashboard batchId={batch[1] ?? null} />
  if (/^\/tools\/?$/.test(path)) return <ToolLibraryPage />
  const cmp = path.match(/^\/compare\/([a-f0-9]+)\/([a-f0-9]+)\/?$/)
  if (cmp) return <RevisionDiffPage oldId={cmp[1]} newId={cmp[2]} />
  const quote = path.match(/^\/quote\/([a-f0-9]+)\/?$/)
  if (quote) return <QuoteCalculatorPage jobId={quote[1]} />
  const tpl = path.match(/^\/templates(?:\/([a-z0-9_-]+))?\/?$/)
  if (tpl) return <TemplatesPage templateId={tpl[1] ?? null} />
  if (/^\/accuracy\/?$/.test(path)) return <AccuracyDashboardPage />
  const settings = path.match(/^\/settings(?:\/(vises|machines|printers|rates|integrations|system))?\/?$/)
  if (settings) return <SettingsPage tab={(settings[1] as 'vises' | 'machines' | 'printers' | 'rates' | 'integrations' | 'system') ?? 'machines'} />
  return <App />
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Root />
  </StrictMode>,
)