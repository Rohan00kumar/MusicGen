import React, { useState } from 'react'
import { BarChart3, RefreshCw, Sparkles } from 'lucide-react'
import { api } from '../services/api'

export function AnalyticsPage({ analytics, onRefresh }) {
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')

  async function collect() {
    setBusy(true)
    setMsg('')
    try {
      const res = await api.collectAnalytics()
      setMsg(res.message)
      onRefresh()
    } catch (err) {
      setMsg(`Error: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-2xl font-bold text-white">Analytics & Feedback Loop</h2>
          <p className="text-sm text-slate-400">Real YouTube metrics only — never fabricated. Insights feed Gemini planning automatically.</p>
        </div>
        <button className="btn-primary" onClick={collect} disabled={busy}>
          <RefreshCw className="h-4 w-4" /> Sync YouTube Stats
        </button>
      </div>

      {msg && <div className="rounded-xl border border-gold/40 bg-gold/10 px-4 py-2 text-xs text-gold">{msg}</div>}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <div className="studio-card"><p className="text-xs text-slate-400">Views</p><p className="mt-1 text-2xl font-bold text-white">{analytics?.total_views ?? 0}</p></div>
        <div className="studio-card"><p className="text-xs text-slate-400">Watch Time (min)</p><p className="mt-1 text-2xl font-bold text-white">{analytics?.total_watch_time_minutes ?? 0}</p></div>
        <div className="studio-card"><p className="text-xs text-slate-400">Likes</p><p className="mt-1 text-2xl font-bold text-white">{analytics?.total_likes ?? 0}</p></div>
        <div className="studio-card"><p className="text-xs text-slate-400">Comments</p><p className="mt-1 text-2xl font-bold text-white">{analytics?.total_comments ?? 0}</p></div>
        <div className="studio-card"><p className="text-xs text-slate-400">Subscribers Gained</p><p className="mt-1 text-2xl font-bold text-emerald-300">{analytics?.subscribers_gained ?? 0}</p></div>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <div className="studio-card space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <BarChart3 className="h-4 w-4 text-cyanaccent" /> Best-Performing Genres
          </div>
          {analytics?.best_genres?.length ? (
            <div className="space-y-2">
              {analytics.best_genres.map((g) => (
                <div key={g.genre} className="flex items-center justify-between rounded-xl bg-panel px-3 py-2 text-xs">
                  <span className="text-slate-200">{g.genre}</span>
                  <span className="text-gold">{g.views} views · {g.videos} videos</span>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-slate-400">No published YouTube videos tracked yet. Metrics appear after your first authorized upload.</p>
          )}
        </div>

        <div className="studio-card space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Sparkles className="h-4 w-4 text-gold" /> Gemini Strategy Insights
          </div>
          <p className="text-xs leading-relaxed text-slate-300">
            {analytics?.ai_insights?.summary || 'Connect YouTube OAuth and publish videos to generate evidence-based strategy insights.'}
          </p>
          {analytics?.ai_insights?.next_concept_suggestions?.length > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-xs text-slate-400">
              {analytics.ai_insights.next_concept_suggestions.map((s, i) => (
                <li key={i}>{s}</li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  )
}
