import React, { useEffect, useState } from 'react'
import { Save, ShieldCheck } from 'lucide-react'
import { api } from '../services/api'

const CATEGORY_LABELS = {
  cost: 'Zero-Cost Enforcement',
  ai: 'Google Gemini (Free Tier)',
  youtube: 'YouTube Data API & OAuth',
  music: 'Music Providers (Suno & ACE-Step)',
  poster: 'Poster Generation (ComfyUI)',
  schedule: 'Daily IST Scheduler',
  content: 'Channel & Niche',
  video: 'FFmpeg Video Quality',
  publishing: 'Publishing Safety Gates',
  storage: 'Local Storage',
  notifications: 'Telegram Notifications',
}

export function SettingsPage({ settingsMap, onRefresh }) {
  const [draft, setDraft] = useState({})
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    const next = {}
    Object.entries(settingsMap || {}).forEach(([k, item]) => {
      next[k] = item.value ?? ''
    })
    setDraft(next)
  }, [settingsMap])

  const grouped = {}
  Object.values(settingsMap || {}).forEach((item) => {
    const cat = item.category || 'general'
    if (!grouped[cat]) grouped[cat] = []
    grouped[cat].push(item)
  })

  async function handleSave() {
    setBusy(true)
    setMsg('')
    try {
      await api.updateSettings(draft)
      setMsg('Settings saved (secrets encrypted at rest in SQLite).')
      onRefresh()
    } catch (err) {
      setMsg(`Save failed: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-2xl font-bold text-white">Studio Settings</h2>
          <p className="text-sm text-slate-400">API keys and OAuth tokens are encrypted at rest using Fernet and never logged or committed.</p>
        </div>
        <button className="btn-primary" onClick={handleSave} disabled={busy}>
          <Save className="h-4 w-4" /> Save Settings
        </button>
      </div>

      {msg && (
        <div className="flex items-center gap-2 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-2 text-xs text-emerald-200">
          <ShieldCheck className="h-4 w-4" /> {msg}
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        {Object.entries(grouped).map(([cat, items]) => (
          <div key={cat} className="studio-card space-y-3">
            <h3 className="text-sm font-semibold text-gold">{CATEGORY_LABELS[cat] || cat}</h3>
            <div className="space-y-3">
              {items.map((item) => (
                <div key={item.key}>
                  <label className="mb-1 flex items-center justify-between text-xs">
                    <span className="font-mono text-slate-200">{item.key}</span>
                    <span className="text-[11px] text-slate-500">{item.description}</span>
                  </label>
                  <input
                    type={item.is_secret ? 'password' : 'text'}
                    value={draft[item.key] ?? ''}
                    onChange={(e) => setDraft((prev) => ({ ...prev, [item.key]: e.target.value }))}
                    placeholder={item.is_secret && item.is_set ? 'Encrypted value saved' : ''}
                    className="w-full rounded-xl border border-borderdim bg-panel px-3 py-2 text-xs text-white focus:border-gold focus:outline-none"
                  />
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
