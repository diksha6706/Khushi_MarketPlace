import { execFileSync } from "child_process";
import fs from "fs";
import path from "path";

const cwd = process.cwd();
const backendDir = fs.existsSync(path.join(cwd, "backend"))
  ? path.join(cwd, "backend")
  : path.resolve(cwd, "../backend");

const pythonBin = path.join(backendDir, ".venv/bin/python");
const seedScript = path.join(backendDir, "tests/e2e_seed.py");

export function runTestDbAction(action) {
  execFileSync(pythonBin, [seedScript, action], {
    cwd: backendDir,
    stdio: "pipe",
    env: {
      ...process.env,
      APP_ENV: "test",
      TEST_DATABASE_URL:
        process.env.TEST_DATABASE_URL ||
        "postgresql+psycopg://diksha6706@127.0.0.1:5432/khushi_marketplace_test",
    },
  });
}
