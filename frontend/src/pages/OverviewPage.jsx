import React from 'react'
import {
  AlertTriangle,
  Clock,
  Film,
  HardDrive,
  IndianRupee,
  Music2,
  Play,
  ShieldCheck,
  UploadCloud,
} from 'lucide-react'
import { StatusBadge } from '../components/StatusBadge'

function StatCard({ label, value, sub, icon: Icon, accent = 'text-gold' }) {
  return (
    <div className="studio-card flex items-start justify-between">
      <div>
        <p className="text-xs font-medium uppercase tracking-wider text-slate-400">{label}</p>
        <p className="mt-2 text-2xl font-bold text-white">{value}</p>
        {sub && <p className="mt-1 text-xs text-slate-400">{sub}</p>}
      </div>
      <div className={`rounded-xl bg-panel p-2.5 ${accent}`}>
        <Icon className="h-5 w-5" />
      </div>
    </div>
  )
}

export function OverviewPage({ overview, onRunDry, onRunLive, busy }) {
  if (!overview) {
    return <div className="studio-card text-sm text-slate-400">Loading studio telemetry...</div>
  }

  const { stats, scheduler, cost, storage_mb, latest_run, hardware, recent_activity } = overview

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-2xl font-bold text-white">Studio Overview</h2>
          <p className="text-sm text-slate-400">
            Daily schedule: <span className="text-slate-200">{scheduler?.daily_run_time || '07:00'} IST</span> ({scheduler?.timezone || 'Asia/Kolkata'}) ·{' '}
            {scheduler?.enabled ? 'Automation Enabled' : 'Automation Paused'}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button className="btn-secondary" onClick={onRunDry} disabled={busy}>
            <Play className="h-4 w-4" />
            Run Dry-Run Test
          </button>
          <button className="btn-primary" onClick={onRunLive} disabled={busy}>
            <Play className="h-4 w-4" />
            Run Pipeline Now
          </button>
        </div>
      </div>

      {hardware?.warnings?.length > 0 && (
        <div className="rounded-2xl border border-amber-500/40 bg-amber-500/10 p-4">
          <div className="flex items-center gap-2 text-sm font-semibold text-amber-300">
            <AlertTriangle className="h-4 w-4" />
            Hardware & Dependency Advisory
          </div>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-amber-100/90">
            {hardware.warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Tracks Generated" value={stats.total_songs} sub={`${stats.total_posters} posters`} icon={Music2} />
        <StatCard label="Videos Rendered" value={stats.total_videos} sub={`${storage_mb.total} MB stored`} icon={Film} accent="text-cyanaccent" />
        <StatCard label="YouTube Uploads" value={stats.total_uploads} sub={`${stats.pending_approvals} awaiting approval`} icon={UploadCloud} accent="text-emerald-400" />
        <StatCard
          label="Subscription Cost"
          value="₹0 / $0"
          sub={`Paid API spend: $${(cost.api_usage_cost_usd || 0).toFixed(2)}`}
          icon={IndianRupee}
          accent="text-emerald-400"
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="studio-card lg:col-span-2">
          <div className="mb-4 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-white">Latest Pipeline Execution</h3>
            {latest_run && <StatusBadge status={latest_run.state} />}
          </div>
          {latest_run ? (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-xs text-slate-300">
                <span>Run ID: <code className="text-gold">{latest_run.run_uid}</code></span>
                <span>Niche: {latest_run.niche}</span>
                <span>Trigger: {latest_run.trigger_type}{latest_run.dry_run ? ' (dry-run)' : ''}</span>
              </div>
              <div className="grid grid-cols-3 gap-2 sm:grid-cols-5 lg:grid-cols-9">
                {latest_run.tasks.map((t) => (
                  <div key={t.id} className="rounded-xl border border-borderdim bg-panel p-2 text-center">
                    <div className="truncate text-[10px] font-medium text-slate-400">{t.stage_name.replace(/_/g, ' ')}</div>
                    <div className="mt-1"><StatusBadge status={t.status} /></div>
                  </div>
                ))}
              </div>
              {latest_run.error_message && (
                <p className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200">{latest_run.error_message}</p>
              )}
            </div>
          ) : (
            <p className="text-sm text-slate-400">No workflow runs yet. Click &ldquo;Run Dry-Run Test&rdquo; to execute the pipeline locally without external API charges.</p>
          )}
        </div>

        <div className="studio-card space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-white">Free-Tier Quotas & Cost</h3>
            <ShieldCheck className="h-4 w-4 text-emerald-400" />
          </div>
          <div className="space-y-3">
            {Object.entries(cost.quotas || {}).map(([name, q]) => {
              const pct = q.limit ? Math.min(100, Math.round((q.used / q.limit) * 100)) : 0
              return (
                <div key={name}>
                  <div className="flex justify-between text-xs">
                    <span className="capitalize text-slate-300">{name.replace('_', '-')}</span>
                    <span className="text-slate-400">
                      {q.used}{q.limit ? ` / ${q.limit}` : ''} {q.unit}
                    </span>
                  </div>
                  <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-panel">
                    <div className="h-full rounded-full bg-gradient-to-r from-cyanaccent to-gold" style={{ width: `${q.limit ? pct : 12}%` }} />
                  </div>
                </div>
              )
            })}
          </div>
          <div className="border-t border-borderdim pt-3 text-[11px] text-slate-400">
            <div className="flex items-center gap-2"><Clock className="h-3.5 w-3.5 text-gold" /> Next run: {scheduler?.next_run_at ? new Date(scheduler.next_run_at).toLocaleString() : 'Not scheduled'}</div>
            <div className="mt-1 flex items-center gap-2"><HardDrive className="h-3.5 w-3.5 text-cyanaccent" /> Free Disk: {hardware?.disk_free_gb} GB · RAM: {hardware?.ram_total_gb} GB</div>
          </div>
        </div>
      </div>

      <div className="studio-card">
        <h3 className="mb-3 text-sm font-semibold text-white">Recent Activity</h3>
        <div className="max-h-64 space-y-2 overflow-y-auto">
          {recent_activity?.length ? recent_activity.map((log) => (
            <div key={log.id} className="flex items-start gap-3 rounded-xl border border-borderdim/70 bg-panel/60 px-3 py-2 text-xs">
              <span className={`font-semibold ${log.level === 'ERROR' ? 'text-rose-400' : log.level === 'WARNING' ? 'text-amber-400' : 'text-cyanaccent'}`}>
                {log.level}
              </span>
              <span className="text-slate-400">[{log.module}]</span>
              <span className="flex-1 text-slate-200">{log.message}</span>
              <span className="shrink-0 text-slate-500">{new Date(log.created_at).toLocaleTimeString()}</span>
            </div>
          )) : <p className="text-xs text-slate-400">No activity logs yet.</p>}
        </div>
      </div>
    </div>
  )
}
