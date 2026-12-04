import { defineConfig, devices } from "@playwright/test";
import { fileURLToPath, URL } from "node:url";

// Browser tests run the real backend, serving the built frontend, against a
// separate database that e2e/global-setup.ts migrates and seeds.
const backend = fileURLToPath(new URL("../backend", import.meta.url));
const python = process.env.E2E_PYTHON ?? `${backend}/.venv/bin/python`;
export const ADMIN_KEY = "e2e-admin-key";
export const serverEnv: Record<string, string> = {
  ...(process.env as Record<string, string>),
  DATABASE_URL: process.env.E2E_DATABASE_URL ?? "postgresql+psycopg://localhost/decision_intelligence_e2e",
  FRONTEND_DIST: fileURLToPath(new URL("./dist", import.meta.url)),
  ADMIN_API_KEY: ADMIN_KEY,
  // Ignore the developer's .env, so sign-in and the App stay off.
  SILS_ENV_FILE: "/dev/null",
  RUN_JOB_WORKER: "false",
  WARM_UP_MODELS: "false",
};

export default defineConfig({
  testDir: "e2e",
  globalSetup: "./e2e/global-setup.ts",
  // The tests change review states, so they run one after another.
  workers: 1,
  forbidOnly: !!process.env.CI,
  use: { baseURL: "http://127.0.0.1:8010", trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: `${python} -m uvicorn app.main:app --port 8010`,
    cwd: backend,
    env: serverEnv,
    url: "http://127.0.0.1:8010/api/v1/health",
  },
});
