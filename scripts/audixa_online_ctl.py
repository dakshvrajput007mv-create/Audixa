"""Manual control & diagnostics utility for Audixa online demo (start / stop / status)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEMO_DATA_DIR = PROJECT_ROOT / "demo_data"
STATE_FILE = DEMO_DATA_DIR / "runtime_state.json"
STOP_FLAG = DEMO_DATA_DIR / "stop.flag"
VERCEL_DOMAIN = os.environ.get("AUDIXA_VERCEL_ORIGIN", "https://audixa-jet.vercel.app").strip().rstrip("/")
LOCAL_DEMO_URL = "http://127.0.0.1:5001"
LOCAL_OFFLINE_URL = "http://127.0.0.1:5000"
CREATE_NO_WINDOW = 0x08000000


def _load_state() -> dict:
    try:
        if STATE_FILE.is_file():
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _find_pids(pattern: str) -> list[int]:
    ps = (
        f"Get-CimInstance Win32_Process | "
        f"Where-Object {{ $_.CommandLine -match '{pattern}' }} | "
        f"Select-Object -ExpandProperty ProcessId"
    )
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True,
        text=True,
        timeout=10,
        creationflags=CREATE_NO_WINDOW,
    )
    return [int(line.strip()) for line in res.stdout.splitlines() if line.strip().isdigit()]


def _kill_pid(pid: int) -> None:
    subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        capture_output=True,
        timeout=10,
        creationflags=CREATE_NO_WINDOW,
    )


def _probe_json(url: str, headers: dict | None = None, method: str = "GET", timeout_s: float = 6.0):
    try:
        req = urllib.request.Request(url, headers=headers or {}, method=method)
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, dict(resp.headers), json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, dict(resp.headers), raw
    except urllib.error.HTTPError as exc:
        return exc.code, {}, None
    except Exception:
        return 0, {}, None


def cmd_start() -> int:
    existing_mgr = _find_pids(r"audixa_online_manager\.py")
    if existing_mgr:
        print(f"Audixa online manager already running (PID {', '.join(map(str, existing_mgr))}).")
    else:
        STOP_FLAG.unlink(missing_ok=True)
        pythonw = PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
        py_bin = pythonw if pythonw.is_file() else (PROJECT_ROOT / ".venv" / "Scripts" / "python.exe")
        mgr_script = PROJECT_ROOT / "scripts" / "audixa_online_manager.py"
        # Use WMI Win32_Process.Create so the manager runs completely independent of terminal/IDE job objects.
        cmd_line = f'"{py_bin}" "{mgr_script}"'
        ps_spawn = (
            "$res = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
            f"-Arguments @{{ CommandLine = '{cmd_line}'; CurrentDirectory = '{PROJECT_ROOT}' }}; "
            "if ($res.ReturnValue -ne 0) { exit 1 }"
        )
        wmi_res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_spawn],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
        if wmi_res.returncode != 0:
            env = os.environ.copy()
            env["AUDIXA_VERCEL_ORIGIN"] = VERCEL_DOMAIN
            subprocess.Popen(
                [str(py_bin), str(mgr_script)],
                cwd=str(PROJECT_ROOT),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW | 0x00000200 | 0x01000000,
            )
        print("Started Audixa online background manager.")

    # Wait up to 60s for backend + tunnel readiness
    deadline = time.monotonic() + 60.0
    while time.monotonic() < deadline:
        st_b, _, ready = _probe_json(f"{LOCAL_DEMO_URL}/ready", timeout_s=3.0)
        state = _load_state()
        t_url = state.get("tunnel_url")
        if st_b == 200 and isinstance(ready, dict) and ready.get("status") == "ready" and t_url:
            st_t, _, _ = _probe_json(f"{t_url}/health", timeout_s=5.0)
            if st_t == 200:
                print(f"Backend ready: {LOCAL_DEMO_URL}/ready")
                print(f"Tunnel live:   {t_url}")
                print(f"Public site:   {VERCEL_DOMAIN}")
                return 0
        time.sleep(1.5)

    print("Services are still initializing. Run CHECK_AUDIXA_STATUS.bat in a few seconds.")
    return 0


def cmd_stop() -> int:
    DEMO_DATA_DIR.mkdir(parents=True, exist_ok=True)
    STOP_FLAG.write_text("stop", encoding="utf-8")

    killed = []
    for label, pat in (
        ("manager", r"audixa_online_manager\.py"),
        ("demo_backend_5001", r"demo_server\.py"),
        ("cloudflared_5001", r"cloudflared.*127\.0\.0\.1:5001"),
    ):
        for pid in _find_pids(pat):
            if pid != os.getpid():
                _kill_pid(pid)
                killed.append(f"{label} (PID {pid})")

    STOP_FLAG.unlink(missing_ok=True)
    if STATE_FILE.is_file():
        try:
            st = _load_state()
            st["tunnel_status"] = "stopped"
            st["backend_status"] = "stopped"
            st["manager_status"] = "stopped"
            STATE_FILE.write_text(json.dumps(st, indent=2), encoding="utf-8")
        except OSError:
            pass

    if killed:
        print("Stopped Audixa online services: " + ", ".join(killed))
    else:
        print("No Audixa online demo processes were running.")
    print("Note: Private offline server on http://127.0.0.1:5000 (if running) was untouched.")
    return 0


def cmd_status() -> int:
    state = _load_state()
    mgr_pids = _find_pids(r"audixa_online_manager\.py")
    be_pids = _find_pids(r"demo_server\.py")
    cf_pids = _find_pids(r"cloudflared.*127\.0\.0\.1:5001")

    st_h, _, h_json = _probe_json(f"{LOCAL_DEMO_URL}/health", timeout_s=4.0)
    st_r, _, r_json = _probe_json(f"{LOCAL_DEMO_URL}/ready", timeout_s=4.0)

    t_url = (state.get("tunnel_url") or "").strip().rstrip("/")
    st_t, _, _ = _probe_json(f"{t_url}/health", timeout_s=6.0) if t_url else (0, {}, None)
    st_cors, cors_hdrs, _ = (
        _probe_json(f"{t_url}/api/session", headers={"Origin": VERCEL_DOMAIN}, method="OPTIONS", timeout_s=6.0)
        if t_url
        else (0, {}, None)
    )

    st_v, _, _ = _probe_json(f"{VERCEL_DOMAIN}/", timeout_s=8.0)
    st_cfg, _, cfg_text = _probe_json(f"{VERCEL_DOMAIN}/assets/js/config.js", timeout_s=8.0)
    live_api = ""
    if isinstance(cfg_text, str):
        m = re.search(r'"API_BASE_URL"\s*:\s*"([^"]*)"', cfg_text)
        live_api = m.group(1).rstrip("/") if m else ""

    st_off, _, _ = _probe_json(f"{LOCAL_OFFLINE_URL}/health", timeout_s=2.0)

    print("=== AUDIXA ONLINE STATUS ===")
    print(f"Background Manager : {'RUNNING (PID ' + str(mgr_pids[0]) + ')' if mgr_pids else 'STOPPED'}")
    print(f"Demo Backend (5001): {'RUNNING (PID ' + str(be_pids[0]) + ')' if be_pids else ('LISTENING' if st_h == 200 else 'STOPPED')}")
    if isinstance(h_json, dict) and isinstance(r_json, dict):
        print(
            f"  Health / Ready   : health={st_h} ({h_json.get('status')}), "
            f"ready={st_r} ({r_json.get('status')}), model_loaded={r_json.get('model_loaded')}, "
            f"active_jobs={h_json.get('active_jobs')}"
        )
    else:
        print(f"  Health / Ready   : unreachable (health={st_h}, ready={st_r})")

    print(f"Cloudflare Tunnel  : {'RUNNING (PID ' + str(cf_pids[0]) + ')' if cf_pids else 'STOPPED'}")
    print(f"  Tunnel URL       : {t_url or 'none'}")
    print(f"  Tunnel /health   : {'OK (200)' if st_t == 200 else f'UNREACHABLE ({st_t})'}")
    cors_ok = st_cors == 204 and cors_hdrs.get("Access-Control-Allow-Origin") == VERCEL_DOMAIN
    print(f"  CORS Preflight   : {'OK' if cors_ok else f'MISMATCH/FAIL ({st_cors})'}")

    print(f"Public Website     : {VERCEL_DOMAIN} -> {'ONLINE (200)' if st_v == 200 else f'ERROR ({st_v})'}")
    print(f"  Vercel API Base  : {live_api or 'unavailable'} ({'MATCHES TUNNEL' if live_api and live_api == t_url else 'OUT OF SYNC'})")
    print(f"Offline Viva (5000): {'RUNNING (200)' if st_off == 200 else 'NOT RUNNING'}")
    if state.get("last_error"):
        print(f"Last Manager Note  : {state['last_error']}")
    return 0


def main() -> int:
    action = sys.argv[1].lower() if len(sys.argv) > 1 else "status"
    if action == "start":
        return cmd_start()
    if action == "stop":
        return cmd_stop()
    if action == "status":
        return cmd_status()
    print("Usage: audixa_online_ctl.py [start|stop|status]")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
