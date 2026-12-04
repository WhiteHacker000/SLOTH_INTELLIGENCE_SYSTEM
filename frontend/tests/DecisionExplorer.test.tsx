import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DecisionExplorer } from "../src/features/decisions/DecisionExplorer";
import { sourceLabel } from "../src/lib/github";

const decision = {
  id: "d1",
  title: "Drop 3.8",
  decision: "Stop supporting Python 3.8.",
  rationale: ["It reached end of life."],
  alternatives: [{ approach: "Keep 3.8", rejection_reason: "Extra CI work." }],
  evidence: [
    {
      excerpt: "3.8 goes end of life this month",
      source_url: "https://github.com/a/b/pull/12#issuecomment-99",
    },
  ],
  code: [],
  review: "unreviewed",
  reviewed_by: null,
};

function respond(status: number, body: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status })),
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("DecisionExplorer", () => {
  it("shows decision, reasons, alternatives and evidence links", async () => {
    respond(200, [decision]);
    render(<DecisionExplorer repositoryId="r1" />);

    expect(await screen.findByText("Stop supporting Python 3.8.")).toBeInTheDocument();
    expect(screen.getByText("It reached end of life.")).toBeInTheDocument();
    expect(screen.getByText(/Keep 3.8 — not chosen: Extra CI work./)).toBeInTheDocument();
    expect(screen.getByText(/3.8 goes end of life this month/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "PR #12 comment on GitHub" })).toHaveAttribute(
      "href",
      decision.evidence[0].source_url,
    );
  });

  it("explains how to get decisions when there are none", async () => {
    respond(200, []);
    render(<DecisionExplorer repositoryId="r1" />);

    expect(await screen.findByText(/Extract decisions/)).toBeInTheDocument();
  });

  it("shows an error", async () => {
    respond(404, { detail: "Repository not found" });
    render(<DecisionExplorer repositoryId="r1" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Repository not found");
  });
});

/** Answers the list request with `list`, and a PATCH with `patch` (or `decision` updated by it). */
function server(list: unknown[], patch?: { status: number; body: unknown }) {
  const fetch = vi.fn((_url: string, init?: RequestInit) => {
    if (init?.method !== "PATCH") return Promise.resolve(new Response(JSON.stringify(list)));
    const body = patch?.body ?? { ...decision, ...JSON.parse(String(init.body)), reviewed_by: "octo" };
    return Promise.resolve(new Response(JSON.stringify(body), { status: patch?.status ?? 200 }));
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

describe("reviewing decisions", () => {
  it("shows the review state, and no buttons to visitors", async () => {
    server([decision]);
    render(<DecisionExplorer repositoryId="r1" />);

    expect(await screen.findByText("Not reviewed yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
  });

  it("hides rejected decisions unless the Rejected filter is on", async () => {
    server([decision, { ...decision, id: "d2", decision: "Use tabs.", review: "rejected" }]);
    render(<DecisionExplorer repositoryId="r1" />);

    await screen.findByText("Stop supporting Python 3.8.");
    expect(screen.queryByText("Use tabs.")).not.toBeInTheDocument();
    fireEvent.click(within(screen.getByRole("group")).getByRole("button", { name: "Rejected" }));
    expect(screen.getByText("Use tabs.")).toBeInTheDocument();
    expect(screen.queryByText("Stop supporting Python 3.8.")).not.toBeInTheDocument();
  });

  it("lets a maintainer confirm a decision", async () => {
    const fetch = server([decision]);
    render(<DecisionExplorer repositoryId="r1" canManage />);

    fireEvent.click(await screen.findByRole("button", { name: "Confirm" }));

    expect(await screen.findByText("Confirmed by octo")).toBeInTheDocument();
    const [url, init] = fetch.mock.calls.at(-1)!;
    expect(url).toBe("/api/v1/repositories/r1/decisions/d1");
    expect(init).toMatchObject({ method: "PATCH", body: JSON.stringify({ review: "confirmed" }) });
  });

  it("saves corrected text", async () => {
    const fetch = server([decision]);
    render(<DecisionExplorer repositoryId="r1" canManage />);

    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Decision"), { target: { value: "Support 3.9 and later." } });
    fireEvent.click(screen.getByRole("button", { name: "Save and confirm" }));

    expect(await screen.findByRole("heading", { name: "Support 3.9 and later." })).toBeInTheDocument();
    expect(JSON.parse(String(fetch.mock.calls.at(-1)![1]!.body))).toEqual({
      title: "Drop 3.8",
      decision: "Support 3.9 and later.",
      rationale: ["It reached end of life."],
    });
  });

  it("shows why a review was refused and keeps the list", async () => {
    server([decision], { status: 403, body: { detail: "Only people who can push to a/b can do this" } });
    render(<DecisionExplorer repositoryId="r1" canManage />);

    fireEvent.click(await screen.findByRole("button", { name: "Reject" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("can push to a/b");
    expect(screen.getByText("Stop supporting Python 3.8.")).toBeInTheDocument();
  });
});

describe("sourceLabel", () => {
  it.each([
    ["https://github.com/a/b/issues/7", "Issue #7"],
    ["https://github.com/a/b/pull/8#discussion_r1", "PR #8 comment"],
    ["https://github.com/a/b/pull/8#pullrequestreview-5", "PR #8 review"],
    ["https://example.com", "GitHub"],
  ])("%s -> %s", (url, label) => {
    expect(sourceLabel(url)).toBe(label);
  });

  it("links the files and lines a decision touched, lines first", async () => {
    const files = Array.from({ length: 9 }, (_, i) => ({
      path: `src/f${i}.py`,
      line: null,
      url: `https://github.com/a/b/blob/main/src/f${i}.py`,
    }));
    const reviewed = { path: "src/cache.py", line: 42, url: "https://github.com/a/b/blob/abc/src/cache.py#L42" };
    respond(200, [{ ...decision, code: [...files, reviewed] }]);
    render(<DecisionExplorer repositoryId="r1" />);

    const line = await screen.findByRole("link", { name: "src/cache.py:42" });
    expect(line).toHaveAttribute("href", reviewed.url);
    const links = screen.getAllByRole("link").filter((a) => a.textContent?.startsWith("src/"));
    expect(links[0]).toBe(line);
    expect(links).toHaveLength(8);
    expect(screen.getByText("and 2 more files")).toBeInTheDocument();
  });

  it("leaves out the code section when no files are known", async () => {
    respond(200, [decision]);
    render(<DecisionExplorer repositoryId="r1" />);

    await screen.findByText("Stop supporting Python 3.8.");
    expect(screen.queryByText("Code")).not.toBeInTheDocument();
  });
});
