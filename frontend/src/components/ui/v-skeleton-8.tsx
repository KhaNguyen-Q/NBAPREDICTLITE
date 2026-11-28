/**
 * Adapted from MagicUI / shadcn "v-skeleton-8" Pattern.
 * This project is not full Tailwind — uses project CSS classes + tokens so light/dark work.
 */
import { Skeleton } from './skeleton'

export function Pattern() {
  return (
    <div className="v-skel-pattern">
      <div className="v-skel-side">
        <div className="v-skel-side-brand">
          <Skeleton className="sk-box sk-6" />
          <Skeleton className="sk-line sk-w-20" />
        </div>

        {[60, 44, 52, 36].map((w, i) => (
          <div className="v-skel-side-row" key={`nav-${i}`}>
            <Skeleton className="sk-box sk-4" />
            <Skeleton className="sk-line" style={{ width: `${w}%` }} />
          </div>
        ))}

        <div className="v-skel-side-group">
          {[48, 56].map((w, i) => (
            <div className="v-skel-side-row" key={`sec-${i}`}>
              <Skeleton className="sk-box sk-4" />
              <Skeleton className="sk-line" style={{ width: `${w}%` }} />
            </div>
          ))}
        </div>

        <div className="v-skel-side-user">
          <Skeleton className="sk-circle sk-7" />
          <div className="v-skel-stack">
            <Skeleton className="sk-line sk-w-20" />
            <Skeleton className="sk-line sk-thin sk-w-16" />
          </div>
        </div>
      </div>

      <div className="v-skel-main">
        <div className="v-skel-main-bar">
          <Skeleton className="sk-line sk-w-32" />
          <div className="v-skel-main-actions">
            <Skeleton className="sk-pill sk-w-20" />
            <Skeleton className="sk-box sk-7" />
          </div>
        </div>

        <div className="v-skel-main-body">
          <div className="v-skel-cards">
            {Array.from({ length: 3 }).map((_, i) => (
              <div className="v-skel-card" key={`card-${i}`}>
                <Skeleton className="sk-line sk-w-16" />
                <Skeleton className="sk-line sk-lg sk-w-20" />
                <Skeleton className="sk-line sk-w-24" />
              </div>
            ))}
          </div>

          <div className="v-skel-list">
            {Array.from({ length: 3 }).map((_, i) => (
              <div className="v-skel-list-row" key={`row-${i}`}>
                <Skeleton className="sk-box sk-8" />
                <div className="v-skel-stack grow">
                  <Skeleton className="sk-line sk-w-40" />
                  <Skeleton className="sk-line sk-w-28" />
                </div>
                <Skeleton className="sk-pill sk-w-14" />
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}

export default Pattern
