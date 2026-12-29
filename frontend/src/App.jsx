import React, { useCallback, useEffect, useState } from 'react'
import { Sidebar } from './components/Sidebar'
import { AnalyticsPage } from './pages/AnalyticsPage'
import { MusicLibraryPage } from './pages/MusicLibraryPage'
import { OverviewPage } from './pages/OverviewPage'
import { PosterStudioPage } from './pages/PosterStudioPage'
import { PublishingStudioPage } from './pages/PublishingStudioPage'
import { SettingsPage } from './pages/SettingsPage'
import { VideoStudioPage } from './pages/VideoStudioPage'
import { WorkflowPage } from './pages/WorkflowPage'
import { api } from './services/api'

export function App() {
  const [page, setPage] = useState('overview')
  const [overview, setOverview] = useState(null)
  const [workflows, setWorkflows] = useState([])
  const [tracks, setTracks] = useState([])
  const [posters, setPosters] = useState([])
  const [videos, setVideos] = useState([])
  const [uploads, setUploads] = useState([])
  const [youtubeStatus, setYoutubeStatus] = useState(null)
  const [analytics, setAnalytics] = useState(null)
  const [settingsMap, setSettingsMap] = useState({})
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const refreshAll = useCallback(async () => {
    try {
      const [ov, wf, mu, po, vi, up, yt, an, st] = await Promise.all([
        api.getOverview(),
        api.getWorkflows(),
        api.getMusic(),
        api.getPosters(),
        api.getVideos(),
        api.getUploads(),
        api.getYouTubeStatus(),
        api.getAnalytics(false),
        api.getSettings(),
      ])
      setOverview(ov)
      setWorkflows(wf.runs || [])
      setTracks(mu.tracks || [])
      setPosters(po.posters || [])
      setVideos(vi.videos || [])
      setUploads(up.uploads || [])
      setYoutubeStatus(yt)
      setAnalytics(an)
      setSettingsMap(st.settings || {})
      setError('')
    } catch (err) {
      setError(`Backend unreachable (${err.message}). Start FastAPI on http://127.0.0.1:8000.`)
    }
  }, [])

  useEffect(() => {
    refreshAll()
    const timer = setInterval(refreshAll, 15000)
    return () => clearInterval(timer)
  }, [refreshAll])

  async function quickRun(dryRun) {
    setBusy(true)
    try {
      await api.runWorkflow({ dry_run: dryRun, duration_seconds: dryRun ? 12 : undefined }, true)
      await refreshAll()
      setPage('workflow')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex min-h-screen flex-col lg:flex-row">
      <Sidebar
        activePage={page}
        onSelect={setPage}
        unreadNotifications={overview?.stats?.unread_notifications || 0}
      />
      <main className="flex-1 overflow-x-hidden p-4 sm:p-6 lg:p-8">
        {error && (
          <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
            {error}
          </div>
        )}
        {page === 'overview' && (
          <OverviewPage
            overview={overview}
            busy={busy}
            onRunDry={() => quickRun(true)}
            onRunLive={() => quickRun(false)}
          />
        )}
        {page === 'workflow' && (
          <WorkflowPage workflows={workflows} overview={overview} onRefresh={refreshAll} />
        )}
        {page === 'music' && <MusicLibraryPage tracks={tracks} onRefresh={refreshAll} />}
        {page === 'posters' && <PosterStudioPage posters={posters} onRefresh={refreshAll} />}
        {page === 'videos' && (
          <VideoStudioPage videos={videos} tracks={tracks} posters={posters} onRefresh={refreshAll} />
        )}
        {page === 'publishing' && (
          <PublishingStudioPage uploads={uploads} youtubeStatus={youtubeStatus} onRefresh={refreshAll} />
        )}
        {page === 'analytics' && <AnalyticsPage analytics={analytics} onRefresh={refreshAll} />}
        {page === 'settings' && <SettingsPage settingsMap={settingsMap} onRefresh={refreshAll} />}
      </main>
    </div>
  )
}

export default App
