import { execFileSync } from "node:child_process";
import { fileURLToPath, URL } from "node:url";

import { serverEnv } from "../playwright.config";

const backend = fileURLToPath(new URL("../../backend", import.meta.url));
const python = process.env.E2E_PYTHON ?? `${backend}/.venv/bin/python`;

export default function globalSetup() {
  for (const args of [["-m", "alembic", "upgrade", "head"], ["-m", "scripts.seed_e2e"]]) {
    execFileSync(python, args, { cwd: backend, env: serverEnv, stdio: "inherit" });
  }
}
