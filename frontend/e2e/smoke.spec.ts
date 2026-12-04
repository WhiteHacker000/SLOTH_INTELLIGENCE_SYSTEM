import { expect, test, type Page } from "@playwright/test";

import { ADMIN_KEY } from "../playwright.config";

async function openDemo(page: Page) {
  await expect(page.getByRole("heading", { name: "Decision Intelligence" })).toBeVisible();
  await page.getByRole("listitem").filter({ hasText: "e2e/demo" }).getByRole("button", { name: "Select" }).click();
  await expect(page.getByRole("heading", { name: "Decisions in e2e/demo" })).toBeVisible();
}

function card(page: Page, text: string) {
  return page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: text }) });
}

function decision(page: Page, text: string) {
  return page.getByRole("heading", { name: text });
}

test("a visitor browses decisions but cannot review them", async ({ page }) => {
  await page.goto("/");
  await openDemo(page);

  await expect(card(page, "Store everything in PostgreSQL.")).toContainText("Confirmed by admin");
  await expect(card(page, "Stop supporting Python 3.8.")).toContainText("Not reviewed yet");
  await expect(decision(page, "Rewrite the backend in Rust.")).toBeHidden();
  await expect(page.getByRole("link", { name: "Issue #1 on GitHub" })).toHaveAttribute(
    "href",
    "https://github.com/e2e/demo/issues/1",
  );
  await expect(page.getByRole("button", { name: "Confirm", exact: true })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Import a repository" })).toBeHidden();

  await page.getByRole("group", { name: "Filter by review" }).getByRole("button", { name: "Rejected" }).click();
  await expect(decision(page, "Rewrite the backend in Rust.")).toBeVisible();
  await expect(decision(page, "Stop supporting Python 3.8.")).toBeHidden();
});

test("a maintainer confirms a decision", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Admin key" }).fill(ADMIN_KEY);
  await page.getByRole("button", { name: "Unlock" }).click();
  await openDemo(page);

  const python = card(page, "Stop supporting Python 3.8.");
  await python.getByRole("button", { name: "Confirm", exact: true }).click();

  await expect(python).toContainText("Confirmed by admin");
  // Saved on the server: still confirmed after a reload, as a visitor.
  await page.reload();
  await openDemo(page);
  await expect(card(page, "Stop supporting Python 3.8.")).toContainText("Confirmed by admin");
});
