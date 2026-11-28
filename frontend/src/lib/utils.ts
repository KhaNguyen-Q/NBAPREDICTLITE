import { clsx, type ClassValue } from 'clsx'

/** Lightweight className helper (no Tailwind merge — project uses CSS classes). */
export function cn(...inputs: ClassValue[]) {
  return clsx(inputs)
}
