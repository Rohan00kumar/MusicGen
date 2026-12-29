import React from 'react'
import {
  Activity,
  BarChart3,
  Film,
  GitBranch,
  Image as ImageIcon,
  Music2,
  Settings,
  ShieldCheck,
  UploadCloud,
} from 'lucide-react'

const NAV_ITEMS = [
  { id: 'overview', label: 'Overview', icon: Activity },
  { id: 'workflow', label: 'Workflow Studio', icon: GitBranch },
  { id: 'music', label: 'Music Library', icon: Music2 },
  { id: 'posters', label: 'Poster Studio', icon: ImageIcon },
  { id: 'videos', label: 'Video Studio', icon: Film },
  { id: 'publishing', label: 'Publishing Studio', icon: UploadCloud },
  { id: 'analytics', label: 'Analytics', icon: BarChart3 },
  { id: 'settings', label: 'Settings', icon: Settings },
]

export function Sidebar({ activePage, onSelect, unreadNotifications = 0 }) {
  return (
    <aside className="flex w-full flex-col border-b border-borderdim bg-surface/95 p-4 lg:min-h-screen lg:w-64 lg:border-b-0 lg:border-r">
      <div className="mb-6 flex items-center gap-3 px-2">
        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-gold to-amber-600 text-obsidian shadow-lg shadow-amber-900/30">
          <Music2 className="h-5 w-5" />
        </div>
        <div>
          <h1 className="text-sm font-bold tracking-tight text-white">AutoTune AI Studio</h1>
          <p className="text-[11px] text-slate-400">Zero-Cost Music Engine</p>
        </div>
      </div>

      <nav className="flex gap-1 overflow-x-auto lg:flex-1 lg:flex-col">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon
          const active = activePage === item.id
          return (
            <button
              key={item.id}
              onClick={() => onSelect(item.id)}
              className={`flex shrink-0 items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition ${
                active
                  ? 'bg-gold/15 text-gold border border-gold/30'
                  : 'text-slate-400 hover:bg-panel hover:text-slate-100 border border-transparent'
              }`}
            >
              <Icon className="h-4 w-4" />
              <span>{item.label}</span>
              {item.id === 'overview' && unreadNotifications > 0 && (
                <span className="ml-auto rounded-full bg-gold px-1.5 py-0.5 text-[10px] font-bold text-obsidian">
                  {unreadNotifications}
                </span>
              )}
            </button>
          )
        })}
      </nav>

      <div className="mt-6 hidden rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3 lg:block">
        <div className="flex items-center gap-2 text-xs font-semibold text-emerald-300">
          <ShieldCheck className="h-4 w-4" />
          Zero-Cost Guard Active
        </div>
        <p className="mt-1 text-[11px] leading-relaxed text-emerald-200/80">
          Paid APIs blocked. Free-tier Flash + open-source local models only.
        </p>
      </div>
    </aside>
  )
}
