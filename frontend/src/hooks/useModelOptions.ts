import { useEffect, useState } from 'react'
import { fetchModelCatalog } from '../api'
import type { ModelCatalog, ModelChoice } from '../types'

export interface ModelOption {
  value: ModelChoice
  label: string
}

const FALLBACK: ModelOption[] = [
  { value: 'champion', label: 'Champion' },
  { value: 'tree', label: 'Tree' },
  { value: 'baseline', label: 'Baseline' },
]

let cached: ModelCatalog | null = null
let inflight: Promise<ModelCatalog | null> | null = null

function loadCatalog(): Promise<ModelCatalog | null> {
  if (cached) return Promise.resolve(cached)
  inflight ??= fetchModelCatalog()
    .then((catalog) => (cached = catalog))
    .catch(() => null)
    .finally(() => {
      inflight = null
    })
  return inflight
}

/**
 * Picker entries that match what the API really serves. When the champion slot holds the baseline
 * (the baseline won the last retrain), Champion and Baseline are one model, so only Champion is listed,
 * labelled with what it is, instead of offering the same numbers twice.
 */
export function modelOptionsFrom(catalog: ModelCatalog | null): ModelOption[] {
  if (!catalog?.models?.length) return FALLBACK
  const options: ModelOption[] = []
  for (const entry of catalog.models) {
    if (entry.same_as) continue
    const plain = entry.id.charAt(0).toUpperCase() + entry.id.slice(1)
    options.push({ value: entry.id, label: `${plain} · ${entry.label}` })
  }
  return options
}

/** One line for under the picker when two slots hold the same model, else null. */
export function duplicateModelNote(catalog: ModelCatalog | null): string | null {
  const dup = catalog?.models?.find((m) => m.same_as)
  if (!dup?.same_as) return null
  const plain = (id: string) => id.charAt(0).toUpperCase() + id.slice(1)
  return `${plain(dup.same_as)} and ${plain(dup.id)} are the same model right now (${dup.label}), so it is listed once.`
}

/** A model id from an old link or default that is no longer offered resolves to the entry it duplicates. */
export function resolveModelChoice(model: ModelChoice, catalog: ModelCatalog | null): ModelChoice {
  const entry = catalog?.models?.find((m) => m.id === model)
  return entry?.same_as ?? model
}

export function useModelCatalog(): ModelCatalog | null {
  const [catalog, setCatalog] = useState<ModelCatalog | null>(cached)
  useEffect(() => {
    let live = true
    loadCatalog().then((c) => {
      if (live && c) setCatalog(c)
    })
    return () => {
      live = false
    }
  }, [])
  return catalog
}
