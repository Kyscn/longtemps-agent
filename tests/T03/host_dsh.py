"""Run the fixed synthetic T03 job through T07 in an isolated installed DSH.

Default: local loopback and recorded response. --live: use the selected desktop
account-model route and the official Windows DSH credential provider. This
probe supports the DSH 0.2.2-rc.3 profile layout verified by T07.
"""
import argparse
from contextlib import contextmanager, nullcontext
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from persona_memory.consolidation import interpret


def selected_account_model(home):
    """Read only the public route selection from the desktop profile patch."""
    profile = home / "profiles/desktop/cordis.patch.yml"
    active = False
    selected = {}
    with profile.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.startswith("- "):
                active = line.strip() == "- id: agent-default-model"
            elif active:
                match = re.fullmatch(r"\s+(model|provider):\s*([a-zA-Z0-9_.-]+)\s*", line)
                if match:
                    selected[match[1]] = match[2]
    if selected.get("provider") != "deepseek-account" or not selected.get("model"):
        raise RuntimeError("live replay requires a selected DSH desktop account-model route")
    return selected["model"]


@contextmanager
def protect_account_file(path):
    """Hold a Windows metadata-only handle denying write and delete during the test."""
    if os.name != "nt" or not path.is_file():
        raise RuntimeError("live mode requires the configured Windows DSH account")
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    open_file.restype = wintypes.HANDLE
    handle = open_file(str(path), 0, 1, None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        raise RuntimeError("could not guarantee read-only access to the configured account")
    try:
        yield
    finally:
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle(handle)


def local_endpoint(reply, captured):
    module = importlib.util.spec_from_file_location("t07_desktop", ROOT / "dsh/tests/host/desktop.py")
    desktop = importlib.util.module_from_spec(module)
    module.loader.exec_module(desktop)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if not self.path.endswith("/messages"):
                self.send_error(404)
                return
            captured.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            payload = desktop.sse(json.dumps(reply, ensure_ascii=False))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def replay(*args):
    output = subprocess.check_output([sys.executable, "-B", str(HERE / "replay.py"), *args], cwd=ROOT)
    return json.loads(output)


def run(live, save_response, case):
    exe = shutil.which("dsh.cmd") or shutil.which("dsh")
    if not exe or not (ROOT / "dsh/dist/host/models.js").exists():
        raise RuntimeError("requires installed DSH and T07's built host (npm run build in dsh)")
    case = case.resolve()
    if live and case not in {HERE / "noodle.json", HERE / "mixed.json"}:
        raise ValueError("live testing accepts only the project's two fictional T03 fixtures")
    fixture = json.loads(case.read_text(encoding="utf-8-sig"))
    job = replay("--case", str(case), "--job")
    captured = []
    real_home = Path(os.environ.get("PERSONA_CONFIGURED_DSH_HOME") or os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
    account = real_home / ".credentials.yaml"
    with tempfile.TemporaryDirectory(prefix="t03-host-") as tmp, (
            protect_account_file(account) if live else nullcontext()):
        work = Path(tmp)
        studio = work / "empty-workspace"
        studio.mkdir()
        jobfile = work / "job.json"
        jobfile.write_text(json.dumps(job, ensure_ascii=False), encoding="utf8")
        result = work / "result.json"
        patch = work / "worker.yml"
        env = dict(os.environ, DSH_HOME=str(work / "dsh-home"), T03_SYNTHETIC_JOB=str(jobfile),
                   T03_TEST_RESULT=str(result), PYTHONDONTWRITEBYTECODE="1")
        server = None
        if live:
            route = selected_account_model(real_home)
            settings = ["- id: authorization", "  disabled: false", "- id: deepseek-account", "  disabled: false",
                        "- id: agent-default-model", "  config:", "    provider: deepseek-account",
                        "    model: " + route, "- id: credentials", "  disabled: false",
                        "  config:", "    path: " + json.dumps(account.as_posix(), ensure_ascii=False)]
        else:
            server = local_endpoint(fixture["recorded_output"], captured)
            env["NO_PROXY"] = "127.0.0.1,localhost"
            env["T03_LOOPBACK_KEY"] = "fixture-local-only"
            settings = ["- id: llm-deepseek", "  config:",
                        f"    baseURL: http://127.0.0.1:{server.server_port}/anthropic",
                        "    apiKeyEnv: T03_LOOPBACK_KEY", "- id: llm-deepseek-account", "  disabled: true"]
        settings += ["- id: session-log-deepseek", "  config:", "    enabled: false",
                     "- id: session-title-llm", "  disabled: true", "- id: agent-instructions", "  disabled: true",
                     "- id: llm-retry", "  disabled: true", "- insert:", "    - id: t03-worker-replay",
                     "      name: " + json.dumps((HERE / "host_dsh.mjs").as_posix(), ensure_ascii=False)]
        patch.write_text("\n".join(settings), encoding="utf8")
        try:
            cli = [exe]
            if os.name == "nt" and Path(exe).suffix == ".cmd":
                install = Path(exe).resolve().parents[4]
                cli = [str(install / "DeepSeek Harness.exe"), "--expose-internals",
                       str(install / "resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js")]
                env["ELECTRON_RUN_AS_NODE"] = "1"
            proc = subprocess.run(cli + ["headless", "--patch", str(patch), "--json", "虚构后台回放"],
                                  env=env, cwd=studio, stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=145)
        finally:
            if server:
                server.shutdown()
                server.server_close()
        if not result.exists():
            # Do not print personal environment, host logs or provider error bodies.
            raise RuntimeError(f"DSH did not dispatch the test plugin (exit {proc.returncode})")
        # The test hook stops the ordinary foreground turn after recording its
        # independent worker result. The result file describes that worker call.
        report = json.loads(result.read_text(encoding="utf8"))
        report.update(mode="configured account model" if live else "official adapter + recorded loopback SSE",
                      job_id=job["job_id"], registered_job=job)
        if not live:
            if len(captured) != 1:
                raise RuntimeError(f"loopback requests={len(captured)}, fetch={report.get('sent_loopback')}, socket={report.get('socket_error')}, frames={report.get('frame_types')}")
            # Exact UTF-8 message text must survive T07 and the wire serializer.
            rendered = json.dumps(captured[0], ensure_ascii=False)
            for message in job["messages"]:
                assert json.dumps(message["content"], ensure_ascii=False) in rendered
            assert not captured[0].get("tools")
            report["captured_synthetic_requests"] = 1
        reply = report.pop("reply", None)
        if reply is None:
            return report
        if save_response:
            save_response.write_text(reply, encoding="utf8")
        try:
            interpreted = interpret(job, reply)
        except ValueError as exc:
            report["validation"] = "rejected"
            report["validation_error"] = str(exc)[:320]
        else:
            report["validation"] = "passed"
            report["proposals"] = [{"action": p["action"], "kind": p["fields"].get("kind"),
                                    "event_date": p["fields"].get("event_date"),
                                    "evidence_refs": p["evidence_refs"]} for p in interpreted["proposals"]]
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--case", type=Path, default=HERE / "noodle.json")
    parser.add_argument("--save-response", type=Path)
    parser.add_argument("--save-report", type=Path)
    args = parser.parse_args()
    report = run(args.live, args.save_response, args.case)
    if args.save_report:
        args.save_report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps({k:v for k,v in report.items() if k != "registered_job"}))
    sys.exit(int(report.get("validation") != "passed"))
