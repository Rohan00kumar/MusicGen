import React, { useState } from 'react'
import { Pause, Play, RefreshCw, SkipForward, Square } from 'lucide-react'
import { StatusBadge } from '../components/StatusBadge'
import { api } from '../services/api'

export function WorkflowPage({ workflows, overview, onRefresh }) {
  const [niche, setNiche] = useState(overview?.supported_niches?.[0] || 'Epic cinematic music')
  const [template, setTemplate] = useState('cinematic')
  const [dryRun, setDryRun] = useState(true)
  const [scheduleTime, setScheduleTime] = useState(overview?.scheduler?.daily_run_time || '07:00')
  const [publishTime, setPublishTime] = useState(overview?.scheduler?.daily_publish_time || '18:00')
  const [statusMsg, setStatusMsg] = useState('')
  const [busy, setBusy] = useState(false)

  const latest = workflows?.[0]

  async function triggerRun() {
    setBusy(true)
    setStatusMsg('')
    try {
      const res = await api.runWorkflow({ niche, video_template: template, dry_run: dryRun, duration_seconds: dryRun ? 12 : undefined }, true)
      setStatusMsg(`Started run ${res.run.run_uid}`)
      onRefresh()
    } catch (e) {
      setStatusMsg(`Error: ${e.message}`)
    } finally {
      setBusy(false)
    }
  }

  async function saveSchedule(e) {
    e.preventDefault()
    setBusy(true)
    try {
      await api.updateSchedule({
        scheduler_enabled: true,
        daily_run_time: scheduleTime,
        daily_publish_time: publishTime,
        daily_analytics_time: '22:00',
        daily_generation_limit: 5,
        daily_upload_limit: 1,
        primary_niche: niche,
        timezone: 'Asia/Kolkata',
      })
      setStatusMsg(`Schedule updated to ${scheduleTime} IST`)
      onRefresh()
    } catch (err) {
      setStatusMsg(`Schedule error: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  async function runAction(fn) {
    setBusy(true)
    try {
      await fn()
      onRefresh()
    } catch (err) {
      setStatusMsg(`Error: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-white">Workflow Studio</h2>
        <p className="text-sm text-slate-400">Interactive autonomous pipeline control, retry recovery, and IST daily scheduler.</p>
      </div>

      {statusMsg && <div className="rounded-xl border border-gold/40 bg-gold/10 px-4 py-2 text-xs text-gold">{statusMsg}</div>}

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="studio-card space-y-4 lg:col-span-2">
          <h3 className="text-sm font-semibold text-white">Launch Pipeline Execution</h3>
          <div className="grid gap-3 sm:grid-cols-3">
            <div>
              <label className="mb-1 block text-xs text-slate-400">Music Niche</label>
              <select value={niche} onChange={(e) => setNiche(e.target.value)} className="w-full rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-slate-100">
                {(overview?.supported_niches || ['Epic cinematic music']).map((n) => (
                  <option key={n} value={n}>{n}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs text-slate-400">Video Template</label>
              <select value={template} onChange={(e) => setTemplate(e.target.value)} className="w-full rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-slate-100">
                {(overview?.supported_templates || ['cinematic', 'visualizer', 'lofi', 'dark_fantasy', 'lyrics']).map((t) => (
                  <option key={t} value={t}>{t.replace('_', ' ')}</option>
                ))}
              </select>
            </div>
            <div className="flex items-end">
              <label className="flex w-full cursor-pointer items-center gap-2 rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-slate-200">
                <input type="checkbox" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} className="accent-gold" />
                Dry-run mode (safe test)
              </label>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <button className="btn-primary" onClick={triggerRun} disabled={busy}>
              <Play className="h-4 w-4" />
              {dryRun ? 'Run Dry-Run Pipeline' : 'Run Live Pipeline'}
            </button>
            {latest && (
              <>
                <button className="btn-secondary" onClick={() => runAction(() => api.pauseWorkflow(latest.id))} disabled={busy}>
                  <Pause className="h-4 w-4" /> Pause Latest
                </button>
                <button className="btn-secondary" onClick={() => runAction(() => api.resumeWorkflow(latest.id))} disabled={busy}>
                  <Play className="h-4 w-4" /> Resume Latest
                </button>
                <button className="btn-danger" onClick={() => runAction(() => api.stopWorkflow(latest.id))} disabled={busy}>
                  <Square className="h-4 w-4" /> Stop
                </button>
              </>
            )}
          </div>
        </div>

        <form onSubmit={saveSchedule} className="studio-card space-y-3">
          <h3 className="text-sm font-semibold text-white">Daily Schedule (IST)</h3>
          <div>
            <label className="mb-1 block text-xs text-slate-400">Daily Start Time (Asia/Kolkata)</label>
            <input type="time" value={scheduleTime} onChange={(e) => setScheduleTime(e.target.value)} className="w-full rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-white" />
          </div>
          <div>
            <label className="mb-1 block text-xs text-slate-400">Daily Publish Time (Asia/Kolkata)</label>
            <input type="time" value={publishTime} onChange={(e) => setPublishTime(e.target.value)} className="w-full rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-white" />
          </div>
          <button type="submit" className="btn-secondary w-full" disabled={busy}>Save Schedule</button>
        </form>
      </div>

      <div className="space-y-4">
        {(workflows || []).map((run) => (
          <div key={run.id} className="studio-card space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="flex items-center gap-2">
                  <code className="text-sm font-semibold text-gold">{run.run_uid}</code>
                  <StatusBadge status={run.state} />
                  {run.dry_run && <StatusBadge status="DRY_RUN" />}
                </div>
                <p className="mt-1 text-xs text-slate-400">
                  {run.niche} · Trigger: {run.trigger_type} · Created {new Date(run.created_at).toLocaleString()}
                </p>
              </div>
              <div className="text-xs text-emerald-300">Cost: ${run.estimated_cost_usd.toFixed(2)}</div>
            </div>

            <div className="grid gap-2 md:grid-cols-3 xl:grid-cols-5">
              {run.tasks.map((t) => (
                <div key={t.id} className="flex flex-col justify-between rounded-xl border border-borderdim bg-panel p-3">
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-slate-200">{t.stage_name.replace(/_/g, ' ')}</span>
                      <StatusBadge status={t.status} />
                    </div>
                    {t.error_message && <p className="mt-2 line-clamp-2 text-[11px] text-rose-300">{t.error_message}</p>}
                  </div>
                  {(t.status === 'FAILED' || t.status === 'WAITING_FOR_AUDIO') && (
                    <div className="mt-3 flex gap-1.5">
                      <button className="btn-secondary flex-1 py-1 text-xs" onClick={() => runAction(() => api.retryStage(run.id, t.stage_name))}>
                        <RefreshCw className="h-3 w-3" /> Retry
                      </button>
                      <button className="btn-secondary py-1 text-xs" onClick={() => runAction(() => api.skipStage(run.id, t.stage_name))}>
                        <SkipForward className="h-3 w-3" />
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        ))}
        {(!workflows || workflows.length === 0) && (
          <div className="studio-card text-sm text-slate-400">No workflow runs recorded yet.</div>
        )}
      </div>
    </div>
  )
}
