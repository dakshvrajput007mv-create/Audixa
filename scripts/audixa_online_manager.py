"""Lightweight single-instance background manager and health monitor for Audixa online demo."""

from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEMO_DATA_DIR = PROJECT_ROOT / "demo_data"
LOG_DIR = DEMO_DATA_DIR / "logs"
STATE_FILE = DEMO_DATA_DIR / "runtime_state.json"
STOP_FLAG = DEMO_DATA_DIR / "stop.flag"
CLOUDFLARED_LOG = LOG_DIR / "cloudflared.log"
BACKEND_LOG = LOG_DIR / "demo_backend.log"
MANAGER_LOG = LOG_DIR / "online_manager.log"

LOCAL_DEMO_URL = "http://127.0.0.1:5001"
VERCEL_DOMAIN = os.environ.get("AUDIXA_VERCEL_ORIGIN", "https://audixa-jet.vercel.app").strip().rstrip("/")
REDEPLOY_COOLDOWN_SECONDS = 180.0
POLL_INTERVAL_SECONDS = 30.0
TUNNEL_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)
CONFIG_URL_RE = re.compile(r'"API_BASE_URL"\s*:\s*"([^"]*)"')

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
DETACHED_FLAGS = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP


def _popen_detached(cmd: list[str], env: dict[str, str] | None = None, stdout_fh=None) -> subprocess.Popen:
    """Launch child process detached from parent console and job object when allowed."""
    kwargs = dict(
        cwd=str(PROJECT_ROOT),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=stdout_fh if stdout_fh is not None else subprocess.DEVNULL,
        stderr=subprocess.STDOUT if stdout_fh is not None else subprocess.DEVNULL,
    )
    try:
        return subprocess.Popen(cmd, creationflags=DETACHED_FLAGS | CREATE_BREAKAWAY_FROM_JOB, **kwargs)
    except OSError:
        return subprocess.Popen(cmd, creationflags=DETACHED_FLAGS, **kwargs)


def _setup_logger() -> logging.Logger:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger("audixa.manager")
    log.setLevel(logging.INFO)
    if not log.handlers:
        handler = RotatingFileHandler(MANAGER_LOG, maxBytes=1_500_000, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        log.addHandler(handler)
    return log


logger = _setup_logger()


def _acquire_single_instance_mutex():
    """Acquire Windows named mutex so only one online manager runs per user session."""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, "Local\\AudixaOnlineDemoManager")
    last_err = kernel32.GetLastError()
    if last_err == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle


def _load_state() -> dict[str, Any]:
    try:
        if STATE_FILE.is_file():
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _save_state(state: dict[str, Any]) -> None:
    DEMO_DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def _find_cloudflared_exe() -> str | None:
    candidates = [
        Path(r"C:\Program Files (x86)\cloudflared\cloudflared.exe"),
        Path(r"C:\Program Files\cloudflared\cloudflared.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "cloudflared.exe",
    ]
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    from shutil import which

    return which("cloudflared")


def _find_vercel_cmd() -> str | None:
    appdata = Path(os.environ.get("APPDATA", "")) / "npm" / "vercel.cmd"
    if appdata.is_file():
        return str(appdata)
    from shutil import which

    return which("vercel.cmd") or which("vercel")


def _find_pids_by_cmdline(pattern: str) -> list[int]:
    """Return PIDs whose command line matches a strict regex pattern (Windows CIM)."""
    ps_cmd = (
        f"Get-CimInstance Win32_Process | "
        f"Where-Object {{ $_.CommandLine -match '{pattern}' }} | "
        f"Select-Object -ExpandProperty ProcessId"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
        pids = []
        for line in res.stdout.splitlines():
            line = line.strip()
            if line.isdigit():
                pids.append(int(line))
        return pids
    except Exception:
        return []


def _kill_pid(pid: int | None) -> None:
    if not pid or pid <= 0 or pid == os.getpid():
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception:
        pass


def _http_get_json(url: str, timeout_s: float = 8.0) -> tuple[int, dict[str, Any] | None]:
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except Exception:
        return 0, None


def _check_cors_preflight(base_url: str, origin: str) -> bool:
    try:
        req = urllib.request.Request(f"{base_url}/api/session", method="OPTIONS", headers={"Origin": origin})
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            return resp.status == 204 and resp.headers.get("Access-Control-Allow-Origin") == origin
    except Exception:
        return False


def _get_live_vercel_api_url() -> tuple[int, str | None]:
    try:
        req = urllib.request.Request(f"{VERCEL_DOMAIN}/assets/js/config.js", method="GET")
        with urllib.request.urlopen(req, timeout=12.0) as resp:
            body = resp.read().decode("utf-8", "replace")
            m = CONFIG_URL_RE.search(body)
            return resp.status, (m.group(1).rstrip("/") if m else "")
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except Exception:
        return 0, None


def _parse_tunnel_url_from_log() -> str | None:
    if not CLOUDFLARED_LOG.is_file():
        return None
    try:
        text = CLOUDFLARED_LOG.read_text(encoding="utf-8", errors="replace")
        matches = TUNNEL_URL_RE.findall(text)
        return matches[-1].rstrip("/") if matches else None
    except OSError:
        return None


def _is_pid_running(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    res = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
        capture_output=True,
        text=True,
        timeout=5,
        creationflags=CREATE_NO_WINDOW,
    )
    return str(pid) in res.stdout


class OnlineManager:
    def __init__(self) -> None:
        self.running = True
        self.state = _load_state()
        self.backend_restart_times: list[float] = []
        self.tunnel_restart_times: list[float] = []
        self.last_redeploy_ts: float = float(self.state.get("last_redeploy_ts", 0.0) or 0.0)

    def _record_state(self, **updates: Any) -> None:
        self.state.update(updates)
        self.state["manager_pid"] = os.getpid()
        self.state["vercel_url"] = VERCEL_DOMAIN
        self.state["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _save_state(self.state)

    def _within_restart_budget(self, timestamps: list[float], max_restarts: int = 5, window_s: float = 900.0) -> int:
        now = time.monotonic()
        timestamps[:] = [t for t in timestamps if (now - t) < window_s]
        if len(timestamps) >= max_restarts:
            return 120
        backoff = [2, 4, 8, 16, 32][min(len(timestamps), 4)]
        timestamps.append(now)
        return backoff

    def ensure_backend(self) -> bool:
        st, payload = _http_get_json(f"{LOCAL_DEMO_URL}/health", timeout_s=4.0)
        if st == 200 and payload and payload.get("status") == "ok":
            if _check_cors_preflight(LOCAL_DEMO_URL, VERCEL_DOMAIN):
                pids = _find_pids_by_cmdline(r"demo_server\.py")
                if pids:
                    self._record_state(backend_pid=pids[0], backend_status="healthy")
                return True
            logger.warning("Running port 5001 backend has mismatched CORS origins; restarting demo_server.py cleanly.")
            for pid in _find_pids_by_cmdline(r"demo_server\.py"):
                _kill_pid(pid)
            time.sleep(1.0)

        python_exe = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
        if not python_exe.is_file():
            logger.error("Virtual environment python missing at %s", python_exe)
            self._record_state(backend_status="error", last_error="Missing .venv python.exe")
            return False

        # Clean any stuck demo_server.py ONLY (never app.py on 5000)
        for pid in _find_pids_by_cmdline(r"demo_server\.py"):
            _kill_pid(pid)

        env = os.environ.copy()
        env["AUDIXA_ALLOWED_ORIGINS"] = VERCEL_DOMAIN

        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log_fh = BACKEND_LOG.open("a", encoding="utf-8")
        proc = _popen_detached([str(python_exe), str(PROJECT_ROOT / "demo_server.py")], env=env, stdout_fh=log_fh)
        log_fh.close()
        logger.info("Started Audixa Windows demo backend (PID %d).", proc.pid)
        self._record_state(backend_pid=proc.pid, backend_status="starting")

        deadline = time.monotonic() + 45.0
        while time.monotonic() < deadline and self.running:
            st_r, ready = _http_get_json(f"{LOCAL_DEMO_URL}/ready", timeout_s=4.0)
            if st_r == 200 and ready and ready.get("status") == "ready":
                logger.info("Demo backend ready on %s (model prewarmed).", LOCAL_DEMO_URL)
                self._record_state(backend_pid=proc.pid, backend_status="ready", last_error=None)
                return True
            time.sleep(1.5)

        st_h, _ = _http_get_json(f"{LOCAL_DEMO_URL}/health", timeout_s=4.0)
        if st_h == 200:
            self._record_state(backend_pid=proc.pid, backend_status="initializing")
            return True
        logger.error("Demo backend failed to become healthy within 45s.")
        self._record_state(backend_status="failed", last_error="Backend startup timeout")
        return False

    def ensure_tunnel(self) -> str | None:
        existing_url = (self.state.get("tunnel_url") or "").strip().rstrip("/")
        running_cf_pids = _find_pids_by_cmdline(r"cloudflared.*127\.0\.0\.1:5001")
        if not existing_url and running_cf_pids:
            existing_url = _parse_tunnel_url_from_log() or ""

        if existing_url and running_cf_pids:
            st, _ = _http_get_json(f"{existing_url}/health", timeout_s=8.0)
            if st == 200:
                self._record_state(tunnel_pid=running_cf_pids[0], tunnel_url=existing_url, tunnel_status="healthy")
                return existing_url

        cf_exe = _find_cloudflared_exe()
        if not cf_exe:
            logger.error("cloudflared executable not found.")
            self._record_state(tunnel_status="error", last_error="cloudflared.exe missing")
            return None

        for pid in running_cf_pids:
            _kill_pid(pid)
        time.sleep(1.0)

        LOG_DIR.mkdir(parents=True, exist_ok=True)
        CLOUDFLARED_LOG.write_text("", encoding="utf-8")
        log_fh = CLOUDFLARED_LOG.open("a", encoding="utf-8")
        proc = _popen_detached(
            [cf_exe, "tunnel", "--url", LOCAL_DEMO_URL, "--no-autoupdate"],
            stdout_fh=log_fh,
        )
        log_fh.close()
        logger.info("Started Cloudflare Quick Tunnel (PID %d) for %s.", proc.pid, LOCAL_DEMO_URL)
        self._record_state(tunnel_pid=proc.pid, tunnel_status="connecting")

        tunnel_url: str | None = None
        registered = False
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline and self.running:
            if CLOUDFLARED_LOG.is_file():
                log_txt = CLOUDFLARED_LOG.read_text(encoding="utf-8", errors="replace")
                matches = TUNNEL_URL_RE.findall(log_txt)
                if matches:
                    tunnel_url = matches[-1].rstrip("/")
                if "Registered tunnel connection" in log_txt:
                    registered = True
            if tunnel_url and registered:
                break
            if proc.poll() is not None:
                logger.error("cloudflared exited prematurely with code %s.", proc.returncode)
                self._record_state(tunnel_status="failed", last_error=f"cloudflared exited ({proc.returncode})")
                return None
            time.sleep(1.0)

        if not tunnel_url:
            logger.error("Timed out waiting for Cloudflare Quick Tunnel URL.")
            self._record_state(tunnel_status="failed", last_error="Tunnel URL timeout")
            return None

        # Wait briefly before first DNS lookup so Windows DNS does not negatively cache NXDOMAIN.
        time.sleep(6.0)
        probe_deadline = time.monotonic() + 35.0
        while time.monotonic() < probe_deadline and self.running:
            st, _ = _http_get_json(f"{tunnel_url}/health", timeout_s=6.0)
            if st == 200 and _check_cors_preflight(tunnel_url, VERCEL_DOMAIN):
                logger.info("Cloudflare Quick Tunnel live & CORS verified: %s", tunnel_url)
                self._record_state(tunnel_pid=proc.pid, tunnel_url=tunnel_url, tunnel_status="healthy", last_error=None)
                return tunnel_url
            if st == 0:
                subprocess.run(["ipconfig", "/flushdns"], capture_output=True, creationflags=CREATE_NO_WINDOW)
            time.sleep(3.0)

        logger.warning("Tunnel %s created, waiting for edge propagation.", tunnel_url)
        self._record_state(tunnel_pid=proc.pid, tunnel_url=tunnel_url, tunnel_status="degraded")
        return tunnel_url

    def sync_vercel_if_needed(self, tunnel_url: str) -> None:
        status, live_api = _get_live_vercel_api_url()
        if status == 200 and live_api == tunnel_url:
            self._record_state(vercel_status="synced", last_error=None)
            return

        now = time.time()
        if (now - self.last_redeploy_ts) < REDEPLOY_COOLDOWN_SECONDS:
            remaining = int(REDEPLOY_COOLDOWN_SECONDS - (now - self.last_redeploy_ts))
            logger.info("Skipping Vercel redeploy (cooldown active, %ds remaining).", remaining)
            return

        vercel_cmd = _find_vercel_cmd()
        if not vercel_cmd:
            logger.error("Vercel CLI not found in PATH or APPDATA.")
            self._record_state(vercel_status="error", last_error="Vercel CLI missing")
            return

        who = subprocess.run(
            [vercel_cmd, "whoami"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
        if who.returncode != 0 or "Logged out" in (who.stdout + who.stderr):
            logger.error("Vercel CLI authentication expired. Manual 'vercel login' required.")
            self._record_state(vercel_status="auth_required", last_error="Vercel CLI login expired; run 'vercel login'")
            return

        if not (PROJECT_ROOT / ".vercel" / "project.json").is_file():
            subprocess.run(
                [vercel_cmd, "link", "--yes", "--project", "audixa"],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                timeout=30,
                creationflags=CREATE_NO_WINDOW,
            )

        logger.info("Updating Vercel API_BASE_URL -> %s", tunnel_url)
        env_res = subprocess.run(
            [vercel_cmd, "env", "add", "API_BASE_URL", "production", "--force"],
            cwd=str(PROJECT_ROOT),
            input=tunnel_url + "\n",
            capture_output=True,
            text=True,
            timeout=45,
            creationflags=CREATE_NO_WINDOW,
        )
        if env_res.returncode != 0:
            logger.error("Failed to update Vercel API_BASE_URL: %s", env_res.stderr[:200])
            self._record_state(vercel_status="error", last_error="Vercel env update failed")
            return

        dep_res = subprocess.run(
            [vercel_cmd, "redeploy", VERCEL_DOMAIN, "--environment", "production", "--json"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=120,
            creationflags=CREATE_NO_WINDOW,
        )
        if dep_res.returncode != 0:
            logger.error("Vercel redeploy failed: %s", dep_res.stderr[:200])
            self._record_state(vercel_status="error", last_error="Vercel redeploy failed")
            return

        self.last_redeploy_ts = time.time()
        self._record_state(last_redeploy_ts=self.last_redeploy_ts, vercel_status="redeployed", last_error=None)

        # Confirm public config.js serves the updated tunnel URL
        for _ in range(12):
            st_c, live_after = _get_live_vercel_api_url()
            if st_c == 200 and live_after == tunnel_url:
                logger.info("Verified %s updated cleanly -> %s", VERCEL_DOMAIN, tunnel_url)
                self._record_state(vercel_status="synced")
                return
            time.sleep(2.0)

    def run_forever(self) -> None:
        STOP_FLAG.unlink(missing_ok=True)
        logger.info("Audixa Online Manager started (PID %d).", os.getpid())

        def _stop_handler(_signum, _frame):
            self.running = False

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, _stop_handler)
            except Exception:
                pass

        if self.ensure_backend():
            tunnel = self.ensure_tunnel()
            if tunnel:
                self.sync_vercel_if_needed(tunnel)

        backend_fail_streak = 0
        tunnel_fail_streak = 0
        cycle = 0

        while self.running:
            if STOP_FLAG.is_file():
                logger.info("Stop flag detected; exiting monitor.")
                break
            time.sleep(POLL_INTERVAL_SECONDS)
            if not self.running or STOP_FLAG.is_file():
                break
            cycle += 1

            # Check local demo backend health
            st_b, _ = _http_get_json(f"{LOCAL_DEMO_URL}/health", timeout_s=4.0)
            if st_b == 200:
                backend_fail_streak = 0
            else:
                backend_fail_streak += 1
                if backend_fail_streak >= 2:
                    delay = self._within_restart_budget(self.backend_restart_times)
                    logger.warning("Demo backend down; restarting after %ds backoff.", delay)
                    time.sleep(delay)
                    if self.running and not STOP_FLAG.is_file():
                        self.ensure_backend()
                    backend_fail_streak = 0

            # Check Cloudflare tunnel every 2nd cycle (60s) or immediately after a backend restart
            if cycle % 2 == 0 or tunnel_fail_streak > 0:
                t_url = (self.state.get("tunnel_url") or "").strip().rstrip("/")
                st_t = 0
                if t_url:
                    st_t, _ = _http_get_json(f"{t_url}/health", timeout_s=8.0)
                if st_t == 200:
                    tunnel_fail_streak = 0
                else:
                    tunnel_fail_streak += 1
                    if tunnel_fail_streak >= 2:
                        delay = self._within_restart_budget(self.tunnel_restart_times)
                        logger.warning("Cloudflare tunnel unreachable; reconnecting after %ds backoff.", delay)
                        time.sleep(delay)
                        if self.running and not STOP_FLAG.is_file():
                            new_url = self.ensure_tunnel()
                            if new_url:
                                self.sync_vercel_if_needed(new_url)
                        tunnel_fail_streak = 0

        self._record_state(manager_status="stopped")


def main() -> None:
    mutex = _acquire_single_instance_mutex()
    if mutex is None:
        logger.info("Audixa Online Manager is already running; exiting duplicate instance.")
        return
    try:
        OnlineManager().run_forever()
    finally:
        try:
            ctypes.windll.kernel32.CloseHandle(mutex)
        except Exception:
            pass


if __name__ == "__main__":
    main()
