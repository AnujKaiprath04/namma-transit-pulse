/** Small UI primitives: cards, buttons, badges and the loading / empty / error states. */

import clsx from "clsx";
import { AlertTriangle, Inbox, RefreshCw } from "lucide-react";
import type { ButtonHTMLAttributes, ReactNode } from "react";

export function Card({
  title,
  subtitle,
  action,
  children,
  className,
  bodyClassName,
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
}) {
  return (
    <section className={clsx("rounded-xl border border-border bg-card", className)}>
      {(title || action) && (
        <header className="flex items-start justify-between gap-3 border-b border-border px-4 py-3">
          <div className="min-w-0">
            {title && <h2 className="text-sm font-semibold text-fg">{title}</h2>}
            {subtitle && <p className="mt-0.5 text-xs text-muted">{subtitle}</p>}
          </div>
          {action}
        </header>
      )}
      <div className={clsx("p-4", bodyClassName)}>{children}</div>
    </section>
  );
}

export function Stat({
  label,
  value,
  hint,
  tone = "default",
  loading,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "default" | "good" | "warn" | "bad";
  loading?: boolean;
}) {
  return (
    <div className="min-w-0 rounded-xl border border-border bg-card px-4 py-3">
      <div className="truncate text-xs text-muted">{label}</div>
      {loading ? (
        <Skeleton className="mt-1.5 h-7 w-20" />
      ) : (
        <div
          className={clsx(
            "tabular mt-0.5 whitespace-nowrap font-mono text-xl font-semibold",
            tone === "good" && "text-accent",
            tone === "warn" && "text-amber",
            tone === "bad" && "text-red",
          )}
        >
          {value}
        </div>
      )}
      {hint && <div className="mt-0.5 truncate text-xs text-subtle">{hint}</div>}
    </div>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={clsx("skeleton rounded-md", className)} aria-hidden />;
}

export function EmptyState({
  title,
  children,
  icon,
  className,
}: {
  title: string;
  children?: ReactNode;
  icon?: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={clsx(
        "flex flex-col items-center justify-center gap-2 px-6 py-10 text-center",
        className,
      )}
    >
      <div className="text-subtle">{icon ?? <Inbox size={28} strokeWidth={1.5} />}</div>
      <div className="text-sm font-medium text-fg">{title}</div>
      {children && <div className="max-w-md text-xs leading-relaxed text-muted">{children}</div>}
    </div>
  );
}

export function ErrorState({
  error,
  onRetry,
  className,
}: {
  error: unknown;
  onRetry?: () => void;
  className?: string;
}) {
  const message = error instanceof Error ? error.message : "Something went wrong";
  return (
    <div
      role="alert"
      className={clsx(
        "flex flex-col items-center justify-center gap-2 px-6 py-10 text-center",
        className,
      )}
    >
      <AlertTriangle size={26} strokeWidth={1.5} className="text-red" />
      <div className="text-sm font-medium">Could not load this</div>
      <div className="max-w-md text-xs text-muted">
        {message === "Failed to fetch" ? "The API is not reachable. Is `make api` running?" : message}
      </div>
      {onRetry && (
        <Button variant="ghost" onClick={onRetry} className="mt-1">
          <RefreshCw size={14} /> Retry
        </Button>
      )}
    </div>
  );
}

export function Button({
  variant = "default",
  size = "md",
  className,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "default" | "primary" | "ghost" | "danger";
  size?: "sm" | "md";
}) {
  return (
    <button
      type="button"
      {...props}
      className={clsx(
        "inline-flex items-center justify-center gap-1.5 rounded-lg border font-medium transition-colors",
        "disabled:cursor-not-allowed disabled:opacity-50",
        size === "sm" ? "h-7 px-2.5 text-xs" : "h-9 px-3 text-sm",
        variant === "default" && "border-border bg-card-2 text-fg hover:border-subtle",
        variant === "primary" && "border-transparent bg-accent text-white hover:brightness-110",
        variant === "ghost" && "border-transparent bg-transparent text-muted hover:bg-card-2 hover:text-fg",
        variant === "danger" && "border-red/40 bg-red/10 text-red hover:bg-red/20",
        className,
      )}
    />
  );
}

export function Badge({
  children,
  tone = "default",
  className,
}: {
  children: ReactNode;
  tone?: "default" | "good" | "warn" | "bad" | "info";
  className?: string;
}) {
  return (
    <span
      className={clsx(
        "inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] font-medium",
        tone === "default" && "border-border bg-card-2 text-muted",
        tone === "good" && "border-accent/30 bg-accent/10 text-accent",
        tone === "warn" && "border-amber/30 bg-amber/10 text-amber",
        tone === "bad" && "border-red/30 bg-red/10 text-red",
        tone === "info" && "border-blue/30 bg-blue/10 text-blue",
        className,
      )}
    >
      {children}
    </span>
  );
}

/** Segmented control (radio group) for small option sets. */
export function Segmented<T extends string | number>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: { value: T; label: ReactNode }[];
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-lg border border-border bg-card-2 p-0.5">
      {options.map((o) => (
        <button
          key={String(o.value)}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          onClick={() => onChange(o.value)}
          className={clsx(
            "rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
            o.value === value ? "bg-card text-fg shadow-sm" : "text-muted hover:text-fg",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function PageHeader({
  title,
  description,
  action,
}: {
  title: string;
  description?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="mt-1 max-w-3xl text-sm text-muted">{description}</p>}
      </div>
      {action}
    </div>
  );
}
