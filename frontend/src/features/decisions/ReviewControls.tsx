import { useState } from "react";

import { Button } from "@/components/ui/button";
import type { Decision } from "@/types/api";

export type ReviewChange = Partial<Pick<Decision, "review" | "title" | "decision" | "rationale">>;

export function ReviewBadge({ decision }: { decision: Decision }) {
  if (decision.review === "confirmed") {
    return (
      <span className="rounded bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-800">
        Confirmed{decision.reviewed_by && ` by ${decision.reviewed_by}`}
      </span>
    );
  }
  if (decision.review === "rejected") {
    return <span className="rounded bg-red-50 px-2 py-0.5 text-xs font-medium text-red-800">Rejected</span>;
  }
  return <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600">Not reviewed yet</span>;
}

export function ReviewActions({
  decision,
  onReview,
  onEdit,
}: {
  decision: Decision;
  onReview: (change: ReviewChange) => void;
  onEdit: () => void;
}) {
  return (
    <div className="mt-3 flex flex-wrap gap-2">
      {decision.review !== "confirmed" && (
        <Button variant="secondary" onClick={() => onReview({ review: "confirmed" })}>
          Confirm
        </Button>
      )}
      {decision.review !== "rejected" && (
        <Button variant="secondary" onClick={() => onReview({ review: "rejected" })}>
          Reject
        </Button>
      )}
      <Button variant="secondary" onClick={onEdit}>
        Edit
      </Button>
    </div>
  );
}

const field = "mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm";

/** Correct what the model extracted. Saving also confirms the decision. */
export function EditForm({
  decision,
  onSave,
  onCancel,
}: {
  decision: Decision;
  onSave: (change: ReviewChange) => void;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState(decision.title);
  const [text, setText] = useState(decision.decision);
  const [reasons, setReasons] = useState(decision.rationale.join("\n"));

  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        const rationale = reasons.split("\n").map((r) => r.trim()).filter(Boolean);
        onSave({ title: title.trim(), decision: text.trim(), rationale });
      }}
    >
      <label className="block text-sm font-medium text-slate-700">
        Title
        <input className={field} value={title} onChange={(e) => setTitle(e.target.value)} required maxLength={200} />
      </label>
      <label className="block text-sm font-medium text-slate-700">
        Decision
        <textarea className={field} value={text} onChange={(e) => setText(e.target.value)} required maxLength={2000} />
      </label>
      <label className="block text-sm font-medium text-slate-700">
        Why (one reason per line)
        <textarea className={field} value={reasons} onChange={(e) => setReasons(e.target.value)} rows={3} />
      </label>
      <div className="flex gap-2">
        <Button type="submit">Save and confirm</Button>
        <Button type="button" variant="secondary" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
