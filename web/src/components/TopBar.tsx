import { BookOpen, Database, LayoutGrid, Moon, Search, Sun } from 'lucide-react';

interface TopBarProps {
  activeView: 'workbench' | 'status';
  onChangeView: (v: 'workbench' | 'status') => void;
  onOpenPalette: () => void;
  onOpenGlossary: () => void;
  dark: boolean;
  onToggleTheme: () => void;
  snapshotDate: string | null;
  calcVersion: string;
  navAdjVersion: string;
}

export function TopBar({
  activeView,
  onChangeView,
  onOpenPalette,
  onOpenGlossary,
  dark,
  onToggleTheme,
  snapshotDate,
  calcVersion,
  navAdjVersion,
}: TopBarProps) {
  return (
    <header className="glass-bar sticky top-0 z-30 h-[52px] w-full border-b border-[var(--border)]">
      <div className="mx-auto flex h-full max-w-[1920px] items-center justify-between gap-3 px-4 lg:px-5">
        {/* Left: Bespoke geometric brand + segmented nav */}
        <div className="flex items-center gap-4 min-w-0">
          <button
            type="button"
            onClick={() => onChangeView('workbench')}
            className="flex items-center gap-2.5 text-left group shrink-0"
          >
            <span
              className="relative flex h-8 w-8 items-center justify-center rounded-[10px] transition-transform duration-200 group-hover:scale-[1.04]"
              style={{
                background: dark
                  ? 'linear-gradient(135deg, #2563EB 0%, #1E3A8A 65%, #0F172A 100%)'
                  : 'linear-gradient(135deg, #0B1120 0%, #1E3A8A 100%)',
                boxShadow: dark
                  ? '0 2px 10px rgba(37, 99, 235, 0.35), inset 0 1px 0 rgba(255,255,255,0.22)'
                  : '0 2px 8px rgba(11, 17, 32, 0.24), inset 0 1px 0 rgba(255,255,255,0.18)',
              }}
            >
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <path
                  d="M3.5 17.5L9.2 11.8L13.4 14.8L20.5 6.8"
                  stroke="#FFFFFF"
                  strokeWidth="2.35"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
                <circle cx="20.5" cy="6.8" r="2.3" fill="#38BDF8" />
              </svg>
            </span>
            <div className="leading-none">
              <div className="flex items-center gap-1.5">
                <span className="text-[15.5px] font-extrabold tracking-[-0.03em] text-[var(--ink-primary)]">
                  FinBase
                </span>
                <span className="hidden sm:inline-block rounded-full border border-[var(--accent-border)] bg-[var(--accent-soft)] px-1.5 py-[1px] text-[9px] font-bold uppercase tracking-[0.08em] text-[var(--accent-ink)]">
                  Terminal
                </span>
              </div>
              <div className="mt-0.5 text-[10px] tracking-[0.02em] text-[var(--ink-muted)] hidden md:block">
                公募基金量化研究工作台 · READ ONLY
              </div>
            </div>
          </button>

          <nav
            aria-label="主导航"
            className="flex items-center rounded-[10px] bg-[var(--bg-subtle)] p-0.5 border border-[var(--border-subtle)] shrink-0"
          >
            <button
              type="button"
              onClick={() => onChangeView('workbench')}
              className={`flex items-center gap-1.5 rounded-[8px] px-3 py-1.5 text-[12.5px] font-medium ${
                activeView === 'workbench'
                  ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]'
                  : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
              }`}
            >
              <LayoutGrid className="h-3.5 w-3.5" />
              <span>研究工作台</span>
            </button>
            <button
              type="button"
              onClick={() => onChangeView('status')}
              className={`flex items-center gap-1.5 rounded-[8px] px-3 py-1.5 text-[12.5px] font-medium ${
                activeView === 'status'
                  ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-xs)]'
                  : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
              }`}
            >
              <Database className="h-3.5 w-3.5" />
              <span>数据状态</span>
            </button>
          </nav>
        </div>

        {/* Center: Global ⌘K Command Palette Trigger */}
        <button
          type="button"
          onClick={onOpenPalette}
          className="hidden md:flex flex-1 max-w-[400px] items-center justify-between gap-2 rounded-[10px] border border-[var(--border)] bg-[var(--bg-subtle)]/75 px-3 py-1.5 text-[12.5px] text-[var(--ink-muted)] transition-all hover:border-[var(--border-strong)] hover:bg-[var(--bg-surface)] hover:text-[var(--ink-secondary)]"
          title="全局秒搜全部 33,594 只基金（快捷键 Ctrl+K 或 /）"
        >
          <span className="flex items-center gap-2 truncate">
            <Search className="h-3.5 w-3.5 shrink-0 text-[var(--ink-faint)]" />
            <span className="truncate">秒搜基金、基金经理、重仓股…</span>
          </span>
          <span className="flex items-center gap-1 shrink-0">
            <kbd className="rounded border border-[var(--border)] bg-[var(--bg-surface)] px-1.5 py-0.5 font-mono text-[10px] font-medium text-[var(--ink-muted)]">
              Ctrl K
            </kbd>
          </span>
        </button>

        {/* Right: Glossary + Theme + Snapshot pill */}
        <div className="flex items-center gap-1.5 shrink-0">
          <button
            type="button"
            onClick={onOpenPalette}
            className="flex md:hidden h-8 w-8 items-center justify-center rounded-[9px] border border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
            aria-label="全局搜索"
          >
            <Search className="h-4 w-4" />
          </button>

          <button
            type="button"
            onClick={onOpenGlossary}
            className="flex items-center gap-1.5 rounded-[9px] border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
            title="小白友好：打开全部量化指标白话解释与公式"
          >
            <BookOpen className="h-3.5 w-3.5 text-[var(--accent)]" />
            <span className="hidden sm:inline">指标词典</span>
          </button>

          <button
            type="button"
            onClick={onToggleTheme}
            className="flex h-8 w-8 items-center justify-center rounded-[9px] border border-[var(--border)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
            title={dark ? '切换为晨光浅色主题' : '切换为暗夜终端主题'}
            aria-label="切换明暗主题"
          >
            {dark ? <Sun className="h-3.5 w-3.5 text-amber-400" /> : <Moon className="h-3.5 w-3.5" />}
          </button>

          {snapshotDate && (
            <div
              className="hidden xl:flex items-center gap-1.5 rounded-[9px] border border-[var(--border)] bg-[var(--bg-subtle)]/70 px-2.5 py-1.5 text-[11px] tabular-nums text-[var(--ink-muted)]"
              title={`M5 指标快照日 ${snapshotDate} · 指标 ${calcVersion} / 复权净值 ${navAdjVersion} · PostgreSQL READ ONLY`}
            >
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
              <span className="font-medium text-[var(--ink-secondary)]">{snapshotDate}</span>
              <span className="text-[var(--ink-faint)]">·</span>
              <span>{calcVersion}/{navAdjVersion}</span>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
