import { useEffect, useState } from "react";

import { Alert, Spinner } from "@/components/ui/status";
import { EditForm, ReviewActions, ReviewBadge, type ReviewChange } from "@/features/decisions/ReviewControls";
import { api } from "@/lib/api";
import { sourceLabel } from "@/lib/github";
import { cn } from "@/lib/utils";
import type { Decision, ReviewState } from "@/types/api";

const REFRESH_MS = 10000;
// Large PRs touch many files; the first few are enough to orient a reader.
const MAX_FILES = 8;

function CodeLinks({ code }: { code: Decision["code"] }) {
  // Exact lines first: they say the most about where the decision lives.
  const sorted = [...code].sort((a, b) => Number(b.line !== null) - Number(a.line !== null));
  const hidden = sorted.length - MAX_FILES;
  return (
    <div className="mt-3">
      <h4 className="text-xs font-semibold uppercase text-slate-500">Code</h4>
      <ul className="mt-1 flex flex-wrap gap-2">
        {sorted.slice(0, MAX_FILES).map((c) => (
          <li key={c.path}>
            <a
              href={c.url}
              target="_blank"
              rel="noreferrer"
              className="rounded bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-800 hover:bg-slate-200"
            >
              {c.line ? `${c.path}:${c.line}` : c.path}
            </a>
          </li>
        ))}
      </ul>
      {hidden > 0 && <p className="mt-1 text-xs text-slate-500">and {hidden} more files</p>}
    </div>
  );
}

// "All" leaves out decisions maintainers rejected; the Rejected filter shows them.
const FILTERS: { label: string; show: (review: ReviewState) => boolean }[] = [
  { label: "All", show: (r) => r !== "rejected" },
  { label: "Confirmed", show: (r) => r === "confirmed" },
  { label: "Unreviewed", show: (r) => r === "unreviewed" },
  { label: "Rejected", show: (r) => r === "rejected" },
];

export function DecisionExplorer({
  repositoryId,
  canManage = false,
}: {
  repositoryId: string;
  canManage?: boolean;
}) {
  const [decisions, setDecisions] = useState<Decision[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState(FILTERS[0]);
  const [editing, setEditing] = useState<string | null>(null);

  async function review(id: string, change: ReviewChange) {
    try {
      const updated = await api<Decision>(`/repositories/${repositoryId}/decisions/${id}`, change, "PATCH");
      setDecisions((list) => list?.map((d) => (d.id === id ? updated : d)) ?? null);
      setEditing(null);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the review.");
    }
  }

  useEffect(() => {
    let active = true;
    const load = () =>
      api<Decision[]>(`/repositories/${repositoryId}/decisions`).then(
        (list) => {
          if (!active) return;
          setDecisions(list);
          setError(null);
        },
        (err: unknown) => {
          if (active) setError(err instanceof Error ? err.message : "Could not load decisions.");
        },
      );
    load();
    // New decisions appear while an extraction is running.
    const timer = setInterval(load, REFRESH_MS);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [repositoryId]);

  if (decisions === null) {
    return error ? <Alert tone="error">{error}</Alert> : <Spinner label="Loading decisions…" />;
  }
  if (decisions.length === 0) {
    return (
      <p className="text-sm text-slate-600">
        No decisions yet. Click "Extract decisions" on the repository above.
      </p>
    );
  }

  const filters = (
    <div role="group" aria-label="Filter by review" className="flex flex-wrap gap-2">
      {FILTERS.map((f) => (
        <button
          key={f.label}
          type="button"
          aria-pressed={f === filter}
          onClick={() => setFilter(f)}
          className={cn(
            "rounded-full border px-3 py-1 text-sm",
            f === filter ? "border-indigo-600 bg-indigo-50 text-indigo-800" : "border-slate-300 text-slate-700",
          )}
        >
          {f.label}
        </button>
      ))}
    </div>
  );
  const shown = decisions.filter((d) => filter.show(d.review));
  const list = (
    <ul className="space-y-4">
      {shown.map((d) => (
        <li key={d.id} className="rounded-lg border border-slate-200 p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <h3 className="font-semibold text-slate-900">{d.decision}</h3>
            <ReviewBadge decision={d} />
          </div>
          {d.rationale.length > 0 && (
            <div className="mt-3">
              <h4 className="text-xs font-semibold uppercase text-slate-500">Why</h4>
              <ul className="mt-1 list-disc pl-5 text-sm text-slate-700">
                {d.rationale.map((reason, i) => (
                  <li key={i}>{reason}</li>
                ))}
              </ul>
            </div>
          )}
          {d.alternatives.length > 0 && (
            <div className="mt-3">
              <h4 className="text-xs font-semibold uppercase text-slate-500">Alternatives</h4>
              <ul className="mt-1 list-disc pl-5 text-sm text-slate-700">
                {d.alternatives.map((alt, i) => (
                  <li key={i}>
                    {alt.approach}
                    {alt.rejection_reason && ` — not chosen: ${alt.rejection_reason}`}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {d.code.length > 0 && <CodeLinks code={d.code} />}
          <div className="mt-3">
            <h4 className="text-xs font-semibold uppercase text-slate-500">Evidence</h4>
            <ul className="mt-1 space-y-2">
              {d.evidence.map((e, i) => (
                <li key={i} className="text-sm">
                  <blockquote className="border-l-2 border-slate-300 pl-3 text-slate-700">
                    "{e.excerpt}"
                  </blockquote>
                  <a href={e.source_url} target="_blank" rel="noreferrer" className="pl-3 text-indigo-700 hover:underline">
                    {sourceLabel(e.source_url)} on GitHub
                  </a>
                </li>
              ))}
            </ul>
          </div>
          {canManage && editing !== d.id && (
            <ReviewActions decision={d} onReview={(change) => review(d.id, change)} onEdit={() => setEditing(d.id)} />
          )}
          {editing === d.id && (
            <div className="mt-4 border-t border-slate-200 pt-4">
              <EditForm decision={d} onSave={(change) => review(d.id, change)} onCancel={() => setEditing(null)} />
            </div>
          )}
        </li>
      ))}
    </ul>
  );
  return (
    <div className="space-y-4">
      {error && <Alert tone="error">{error}</Alert>}
      {filters}
      {shown.length === 0 ? <p className="text-sm text-slate-600">No decisions match this filter.</p> : list}
    </div>
  );
}
