/**
 * Phase 1 app shell.
 *
 * Structure follows docs/design-system.md §4: h-14 topbar, lg:w-60 sidebar
 * that collapses to a scrimmed drawer below lg. The routed views arrive in
 * Phase 13; this exists so the shell, tokens, and both themes are verifiable
 * now rather than asserted.
 */
import {
  FileText,
  LayoutDashboard,
  Menu,
  MessagesSquare,
  Moon,
  Settings,
  Sun,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";

import { applyTheme, cn, getStoredTheme, type Theme } from "./lib/utils";

type DependencyCheck = {
  name: string;
  state: "healthy" | "unhealthy" | "skipped";
  latency_ms: number | null;
  detail: string | null;
};

type Readiness = { status: "ready" | "not_ready"; checks: DependencyCheck[] };

const NAV = [
  { label: "Chat", icon: MessagesSquare },
  { label: "Documents", icon: FileText },
  { label: "Departments", icon: LayoutDashboard },
  { label: "Admin", icon: Settings },
] as const;

// Class names must be written out in full: Tailwind's JIT scans source text
// for complete strings, so an interpolated `bg-${token}` generates no CSS.
const TOKEN_SWATCHES = [
  { label: "brand", chip: "border-brand/30 bg-brand/10 text-brand", dot: "bg-brand" },
  {
    label: "success",
    chip: "border-success/30 bg-success/10 text-success-text",
    dot: "bg-success",
  },
  {
    label: "warning",
    chip: "border-warning/30 bg-warning/10 text-warning-text",
    dot: "bg-warning",
  },
  { label: "info", chip: "border-info/30 bg-info/10 text-info-text", dot: "bg-info" },
  { label: "danger", chip: "border-danger/30 bg-danger/10 text-danger-text", dot: "bg-danger" },
  {
    label: "neutral",
    chip: "border-neutral/30 bg-neutral/10 text-muted-foreground",
    dot: "bg-neutral",
  },
] as const;

function StateBadge({ state }: { state: DependencyCheck["state"] }) {
  // Text-safe colour variants — the bright fills fail 4.5:1 as type in light
  // mode. See design-system.md §7.
  const styles: Record<DependencyCheck["state"], string> = {
    healthy: "border-success/30 bg-success/10 text-success-text",
    unhealthy: "border-danger/30 bg-danger/10 text-danger-text",
    skipped: "border-neutral/30 bg-neutral/10 text-muted-foreground",
  };
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium",
        styles[state],
      )}
    >
      {state}
    </span>
  );
}

export default function App() {
  const [theme, setTheme] = useState<Theme>(getStoredTheme);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  useEffect(() => {
    let cancelled = false;
    fetch("/health/ready")
      .then((r) => r.json() as Promise<Readiness>)
      .then((data) => {
        if (!cancelled) setReadiness(data);
      })
      .catch(() => {
        if (!cancelled) setError("Backend unreachable. Is uvicorn running on :8000?");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="flex min-h-screen flex-col">
      {/* Topbar — h-14 per the design system */}
      <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center gap-2.5 border-b bg-card px-4">
        <button
          type="button"
          onClick={() => setSidebarOpen(true)}
          aria-label="Open navigation"
          className="inline-flex size-11 items-center justify-center rounded-lg hover:bg-muted lg:hidden"
        >
          <Menu className="size-5" />
        </button>

        <div className="flex items-center gap-2">
          <div className="flex size-7 items-center justify-center rounded-md bg-brand text-brand-foreground">
            <span className="text-xs font-bold">EK</span>
          </div>
          <span className="font-semibold tracking-tight">EKBA</span>
          <span className="hidden text-sm text-muted-foreground sm:inline">
            Enterprise Knowledge-Base Automation
          </span>
        </div>

        <button
          type="button"
          onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
          aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
          className="ml-auto inline-flex size-11 items-center justify-center rounded-lg hover:bg-muted lg:size-9"
        >
          {theme === "dark" ? <Sun className="size-5" /> : <Moon className="size-5" />}
        </button>
      </header>

      <div className="flex flex-1">
        {/* Scrim — only below lg, where the sidebar is a drawer */}
        {sidebarOpen && (
          <button
            type="button"
            aria-label="Close navigation"
            onClick={() => setSidebarOpen(false)}
            className="fixed inset-0 z-40 bg-black/30 lg:hidden"
          />
        )}

        <aside
          className={cn(
            "fixed inset-y-0 left-0 z-50 w-60 shrink-0 border-r bg-card p-3 transition-transform duration-150",
            "lg:static lg:z-auto lg:translate-x-0",
            sidebarOpen ? "translate-x-0" : "-translate-x-full",
          )}
        >
          <div className="mb-2 flex h-11 items-center justify-between px-1 lg:hidden">
            <span className="font-semibold">Menu</span>
            <button
              type="button"
              onClick={() => setSidebarOpen(false)}
              aria-label="Close navigation"
              className="inline-flex size-11 items-center justify-center rounded-lg hover:bg-muted"
            >
              <X className="size-5" />
            </button>
          </div>

          <nav className="flex flex-col gap-0.5">
            {NAV.map(({ label, icon: Icon }, index) => (
              <button
                key={label}
                type="button"
                className={cn(
                  "flex items-center gap-2.5 rounded-lg px-3 py-2.5 text-left text-sm transition-colors",
                  index === 0
                    ? "bg-brand/10 font-medium text-brand"
                    : "text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                <Icon className="size-4 shrink-0" />
                {label}
              </button>
            ))}
          </nav>

          <p className="mt-4 px-3 text-xs text-muted-foreground">
            Navigation is inert until Phase 13.
          </p>
        </aside>

        <main className="min-w-0 flex-1 px-4 py-6 lg:px-6">
          <h1 className="text-xl font-semibold tracking-tight">System status</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Phase 1 foundations. Verifies the shell, tokens, both themes, and the backend
            readiness probe.
          </p>

          <section className="mt-5 max-w-2xl rounded-lg border bg-card p-4 shadow-sm">
            <h2 className="mb-3 text-sm font-semibold">Dependencies</h2>

            {error && (
              <div className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">
                {error}
              </div>
            )}

            {!error && !readiness && (
              <div className="text-sm text-muted-foreground">Checking…</div>
            )}

            {readiness?.checks.map((check) => (
              <div
                key={check.name}
                className="flex flex-wrap items-center justify-between gap-2 border-b py-2.5 last:border-0"
              >
                <span className="font-mono text-sm">{check.name}</span>
                <span className="flex items-center gap-3">
                  {check.latency_ms !== null && (
                    <span className="text-xs text-muted-foreground">{check.latency_ms} ms</span>
                  )}
                  <StateBadge state={check.state} />
                </span>
              </div>
            ))}
          </section>

          <section className="mt-4 max-w-2xl rounded-lg border bg-card p-4">
            <h2 className="mb-3 text-sm font-semibold">Token check</h2>
            <div className="flex flex-wrap gap-2">
              {TOKEN_SWATCHES.map(({ label, chip, dot }) => (
                <span
                  key={label}
                  className={cn(
                    "inline-flex items-center rounded-full border px-2.5 py-1 text-xs font-medium",
                    chip,
                  )}
                >
                  <span className={cn("mr-1.5 size-2 rounded-full", dot)} />
                  {label}
                </span>
              ))}
            </div>
            <p className="mt-3 text-xs text-muted-foreground">
              Toggle the theme to check both palettes. Contrast corrections from
              design-system.md §7 are already applied.
            </p>
          </section>
        </main>
      </div>
    </div>
  );
}
