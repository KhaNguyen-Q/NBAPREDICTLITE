import { cn } from '../../lib/utils'

/** shadcn-style Skeleton, adapted to project CSS tokens (light/dark via --muted). */
function Skeleton({ className, style, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn('ui-skeleton', className)}
      style={style}
      {...props}
    />
  )
}

export { Skeleton }
