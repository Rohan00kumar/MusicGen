import React, { useState } from 'react'
import { Sparkles } from 'lucide-react'
import { StatusBadge } from '../components/StatusBadge'
import { api } from '../services/api'

export function PosterStudioPage({ posters, onRefresh }) {
  const [prompt, setPrompt] = useState('')
  const [thumbText, setThumbText] = useState('')
  const [dryRun, setDryRun] = useState(true)
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)

  async function handleGenerate(e) {
    e.preventDefault()
    setBusy(true)
    setMsg('')
    try {
      await api.generatePoster({ prompt: prompt || undefined, thumbnail_text: thumbText || undefined }, dryRun)
      setMsg('Poster generated and validated.')
      onRefresh()
    } catch (err) {
      setMsg(`Poster error: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-white">Poster Studio</h2>
        <p className="text-sm text-slate-400">16:9 cinematic artwork generated via FLUX.1 Schnell / SDXL on ComfyUI, with quality & watermark checks.</p>
      </div>

      <form onSubmit={handleGenerate} className="studio-card space-y-3">
        <div className="grid gap-3 md:grid-cols-3">
          <input value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="Custom cinematic poster prompt (optional)" className="md:col-span-2 rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-white" />
          <input value={thumbText} onChange={(e) => setThumbText(e.target.value)} placeholder="Thumbnail title text" className="rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-white" />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <label className="flex items-center gap-2 text-xs text-slate-300">
            <input type="checkbox" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} className="accent-gold" />
            Generate local dry-run fixture artwork (no ComfyUI required)
          </label>
          <button type="submit" className="btn-primary" disabled={busy}>
            <Sparkles className="h-4 w-4" /> Generate Poster
          </button>
        </div>
        {msg && <p className="text-xs text-gold">{msg}</p>}
      </form>

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {(posters || []).map((p) => (
          <div key={p.id} className="studio-card space-y-3 overflow-hidden p-3">
            {p.image_url && (
              <img src={p.image_url} alt={p.visual_style} className="aspect-video w-full rounded-xl object-cover" />
            )}
            <div className="space-y-2 px-1">
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-semibold text-white">{p.visual_style || 'Artwork'}</span>
                <div className="flex items-center gap-1.5">
                  <StatusBadge status={p.validation_passed ? 'COMPLETED' : 'FAILED'} />
                  {p.is_dry_run_fixture && <StatusBadge status="DRY_RUN" />}
                </div>
              </div>
              <p className="text-xs text-slate-400">
                {p.model_name} · {p.width}×{p.height} · Score: {p.quality_score}
              </p>
              <p className="line-clamp-2 text-[11px] text-slate-500">{p.prompt}</p>
              {p.thumbnail_url && (
                <a href={p.thumbnail_url} target="_blank" rel="noreferrer" className="text-xs text-cyanaccent hover:underline">
                  Preview 1280×720 Thumbnail
                </a>
              )}
            </div>
          </div>
        ))}
        {(!posters || posters.length === 0) && (
          <div className="studio-card text-sm text-slate-400">No posters generated yet.</div>
        )}
      </div>
    </div>
  )
}
