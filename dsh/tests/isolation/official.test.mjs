import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const dshCommand = process.env.PATH.split(path.delimiter)
  .map(dir => path.join(dir, "dsh.cmd")).find(existsSync);
const desktop = process.env.DSH_DESKTOP_EXECUTABLE || (dshCommand &&
  path.resolve(path.dirname(dshCommand), "../../../../DeepSeek Harness.exe"));
const worker = fileURLToPath(new URL("./official-capture.cjs", import.meta.url));

test("installed DSH final Messages payload and canonical tool/result log, including restart", {
  skip: desktop && existsSync(desktop) ? false : "Set DSH_DESKTOP_EXECUTABLE to an installed DSH desktop binary",
}, () => {
  const scratch = mkdtempSync(path.join(tmpdir(), "t08-dsh-"));
  const captures = [];
  try {
    for (const mode of ["off", "on"]) {
      for (const phase of ["initial", "restart"]) {
        const child = spawnSync(desktop, ["--expose-internals", worker, mode, phase, scratch], {
          encoding: "utf8", windowsHide: true, timeout: 25_000,
          env: {...process.env, ELECTRON_RUN_AS_NODE: "1"},
        });
        assert.ifError(child.error);
        assert.equal(child.status, 0, child.stderr + child.stdout);
        const lines = readFileSync(path.join(scratch, mode + "-" + phase + ".jsonl"), "utf8").trim().split("\n");
        assert.equal(lines.length, phase === "initial" ? 11 : 1);
        captures.push(...lines);
      }
    }
    if (process.env.T08_CAPTURE_FILE) {
      writeFileSync(process.env.T08_CAPTURE_FILE, captures.join("\n") + "\n", "utf8");
    }
  } finally {
    rmSync(scratch, {recursive: true, force: true});
  }
});
