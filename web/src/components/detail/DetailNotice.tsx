import type { ReactNode } from 'react';
import { AlertTriangle, Info, ShieldAlert } from 'lucide-react';

export function DetailNotice({
  kind,
  children,
  action,
}: {
  kind: 'info' | 'warn' | 'danger';
  children: ReactNode;
  action?: ReactNode;
}) {
  const styles =
    kind === 'danger'
      ? { bg: 'var(--pos-soft)', border: 'var(--pos-border)', color: 'var(--pos)', Icon: ShieldAlert }
      : kind === 'warn'
        ? { bg: 'var(--warn-soft)', border: 'var(--warn-border)', color: 'var(--warn)', Icon: AlertTriangle }
        : { bg: 'var(--accent-soft)', border: 'var(--accent-border)', color: 'var(--accent-ink)', Icon: Info };
  const { Icon } = styles;
  return (
    <div
      className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2 text-[12px] leading-relaxed"
      style={{ background: styles.bg, borderColor: styles.border, color: styles.color }}
    >
      <div className="flex items-start gap-2 min-w-0 flex-1">
        <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
        <span>{children}</span>
      </div>
      {action}
    </div>
  );
}
