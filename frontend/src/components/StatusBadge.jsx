import React from 'react'

const TONES = {
  COMPLETED: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  PUBLISHED: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  APPROVED: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  SCHEDULED: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/30',
  AWAITING_APPROVAL: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  WAITING_FOR_AUDIO: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  PENDING: 'bg-slate-500/15 text-slate-300 border-slate-500/30',
  SKIPPED: 'bg-slate-500/15 text-slate-400 border-slate-500/30',
  RUNNING: 'bg-sky-500/15 text-sky-300 border-sky-500/30 animate-pulse',
  RENDERING: 'bg-sky-500/15 text-sky-300 border-sky-500/30 animate-pulse',
  FAILED: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  REJECTED: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  BLOCKED_RIGHTS: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  DRY_RUN: 'bg-violet-500/15 text-violet-300 border-violet-500/30',
  DRY_RUN_SKIPPED: 'bg-violet-500/15 text-violet-300 border-violet-500/30',
  DRY_RUN_READY: 'bg-violet-500/15 text-violet-300 border-violet-500/30',
}

export function StatusBadge({ status }) {
  const key = String(status || 'PENDING').toUpperCase()
  const cls = TONES[key] || 'bg-slate-500/15 text-slate-300 border-slate-500/30'
  return (
    <span className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tracking-wide ${cls}`}>
      {key.replace(/_/g, ' ')}
    </span>
  )
}
