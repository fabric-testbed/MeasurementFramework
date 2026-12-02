# MF web UI: a landing page for the meas node plus controls for the MF
# services (start/stop, Prometheus settings, iperf tests).
#
# Served by nginx (Prometheus docker stack) at https://<meas node>/mf/ over a
# unix socket, so it has no TCP port of its own. Reach it the same way as
# Grafana: through mfportal's proxied "ui" port, or an SSH tunnel to port 443
# (mflib: mf.grafana_tunnel, then https://localhost:<port>/mf/).
#
# Security model:
#   * Log in with a Grafana account (checked against Grafana's /api/user).
#     Any Grafana user can view; changes need a Grafana server admin.
#   * Actions are a fixed table of (service, command) pairs below. Each runs
#     /home/mfuser/services/<service>/<command>.py, the same script
#     mflib's create/start/stop/update/info run, with a validated
#     data.json. Nothing from a request is ever run as a command or passed
#     to a shell.
#   * POSTs need the X-MF-Requested header (not settable cross-site without
#     CORS, which this app doesn't allow) and a SameSite=Strict session cookie.

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Literal, Optional

import requests
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from urllib3.exceptions import InsecureRequestWarning

import web_ui_utilities as wu

requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)

GRAFANA_API = "https://localhost/grafana/api"  # meas node nginx, self-signed cert
SESSION_COOKIE = "mf_web_ui_session"
COOKIE_PATH = "/mf/"            # the browser-side path (nginx strips /mf)
SESSION_SECONDS = 8 * 3600
JOB_TIMEOUT_SECONDS = 1800
STATIC_DIR = os.path.join(wu.this_service_dir, "static")
INSTALL_NAME = "fabric_prometheus"
PROMETHEUS_INSTALL_VARS = os.path.join(wu.services_dir, "prometheus", "extra_files", "install_vars.json")

DURATION_RE = re.compile(r"^(\d+)(ms|s|m|h|d|w|y)$")
_UNIT_SECONDS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "y": 31536000}
NODE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")


def _duration_seconds(value):
    m = DURATION_RE.fullmatch(value)
    if not m:
        raise ValueError("use a number and a unit, e.g. 30s, 5m, 15d")
    return int(m.group(1)) * _UNIT_SECONDS[m.group(2)]


# ------------------------------------------------------------------ data models
# One model per (service, command) that takes data. Extra fields are rejected.

class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoData(_Strict):
    pass


class PrometheusSettings(_Strict):
    scrape_interval: Optional[str] = None
    evaluation_interval: Optional[str] = None
    retention_time: Optional[str] = None

    @field_validator("scrape_interval", "evaluation_interval")
    @classmethod
    def _interval(cls, v):
        if v is not None and not 5 <= _duration_seconds(v) <= 600:
            raise ValueError("must be between 5s and 10m")
        return v

    @field_validator("retention_time")
    @classmethod
    def _retention(cls, v):
        if v is not None and not 3600 <= _duration_seconds(v) <= 365 * 86400:
            raise ValueError("must be between 1h and 365d")
        return v


class PrometheusUpdate(_Strict):
    settings: PrometheusSettings = Field(default_factory=PrometheusSettings)


class IperfStart(_Strict):
    client: str
    server: str
    protocol: Literal["tcp", "udp"] = "tcp"
    duration: int = Field(10, ge=1, le=600)
    parallel: int = Field(1, ge=1, le=16)
    bandwidth: Optional[str] = Field(None, pattern=r"^\d+(\.\d+)?[KMG]?$")
    reverse: bool = False
    network: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9_.-]{1,64}$")

    @field_validator("client", "server")
    @classmethod
    def _node(cls, v):
        if not NODE_NAME_RE.fullmatch(v):
            raise ValueError("not a valid node name")
        return v


class IperfStop(_Strict):
    run_id: Optional[str] = Field(None, pattern=r"^[0-9a-z-]{1,40}$")
    all: bool = False


class IperfInfo(_Strict):
    refresh: bool = False


# ------------------------------------------------------------------ services
# kind: how status is found.  commands: command -> (data model, admin only).

SERVICES = OrderedDict([
    ("prometheus", {
        "label": "Prometheus",
        "description": "Metrics collection. Stop pauses collection; Grafana and this page stay up.",
        "containers": [f"{INSTALL_NAME}-prometheus", f"{INSTALL_NAME}-blackbox"],
        "commands": {"start": (NoData, True), "stop": (NoData, True), "update": (PrometheusUpdate, True)},
    }),
    ("elk", {
        "label": "ELK",
        "description": "Elasticsearch, Logstash and Kibana log collection.",
        "containers": ["es01", "kibana", "logstash"],
        "commands": {"start": (NoData, True), "stop": (NoData, True)},
    }),
    ("meas_node_server", {
        "label": "Meas node API",
        "description": "Read-only status API used by mfportal (port 5000).",
        "systemd": "meas-node-server",
        "commands": {"start": (NoData, True), "stop": (NoData, True)},
    }),
    ("route_flow", {
        "label": "Route flow dashboard",
        "description": "Per-route traffic counters and the animated topology dashboard.",
        "created_marker": os.path.join(wu.services_dir, "route_flow", "topology.json"),
        "commands": {},
    }),
    ("iperf", {
        "label": "iperf3 tests",
        "description": "Run iperf3 between experiment nodes. Traffic shows on the route flow dashboard.",
        "panel": True,
        "commands": {"start": (IperfStart, True), "stop": (IperfStop, True), "info": (IperfInfo, False)},
    }),
])


def _docker_states():
    try:
        r = subprocess.run(["sudo", "-n", "docker", "ps", "-a", "--format", "{{.Names}}\t{{.State}}"],
                           capture_output=True, text=True, timeout=15)
        return dict(line.split("\t", 1) for line in r.stdout.splitlines() if "\t" in line)
    except Exception:
        logging.exception("docker ps failed")
        return None


def service_status(name, spec, docker_states):
    if "systemd" in spec:
        if not os.path.exists(f"/etc/systemd/system/{spec['systemd']}.service"):
            return {"state": "not created"}
        r = subprocess.run(["systemctl", "is-active", spec["systemd"]], capture_output=True, text=True)
        state = r.stdout.strip() or "unknown"
        return {"state": "running" if state == "active" else "stopped"}
    if "containers" in spec:
        if docker_states is None:
            return {"state": "unknown"}
        found = {c: docker_states.get(c) for c in spec["containers"]}
        present = [s for s in found.values() if s]
        if not present:
            return {"state": "not created", "containers": found}
        running = all(s == "running" for s in present)
        return {"state": "running" if running else ("stopped" if not any(s == "running" for s in present) else "partly running"),
                "containers": found}
    if "created_marker" in spec:
        return {"state": "created" if os.path.exists(spec["created_marker"]) else "not created"}
    return {"state": "available" if os.path.isdir(os.path.join(wu.services_dir, name)) else "not installed"}


# ------------------------------------------------------------------ jobs

class Jobs:
    """Runs service scripts in background threads, one at a time per service."""

    def __init__(self, keep=50):
        self._jobs = OrderedDict()
        self._locks = {}
        self._mutex = threading.Lock()
        self._keep = keep

    def _lock_for(self, service):
        with self._mutex:
            return self._locks.setdefault(service, threading.Lock())

    def start(self, service, command, data, user):
        lock = self._lock_for(service)
        if not lock.acquire(blocking=False):
            raise HTTPException(409, f"another {service} command is still running")
        job = {"id": uuid.uuid4().hex[:12], "service": service, "command": command, "user": user,
               "state": "running", "started": _now(), "finished": None, "result": None}
        with self._mutex:
            self._jobs[job["id"]] = job
            while len(self._jobs) > self._keep:
                self._jobs.popitem(last=False)
        threading.Thread(target=self._run, args=(job, data, lock), daemon=True).start()
        return job

    def _run(self, job, data, lock):
        service, command = job["service"], job["command"]
        service_dir = os.path.join(wu.services_dir, service)
        try:
            # Same contract as mflib's Core._run_on_meas_node: data.json, then the script.
            os.makedirs(os.path.join(service_dir, "data"), exist_ok=True)
            with open(os.path.join(service_dir, "data", "data.json"), "w") as f:
                json.dump(data, f)
            r = subprocess.run([sys.executable, os.path.join(service_dir, f"{command}.py")],
                               cwd=service_dir, capture_output=True, text=True, timeout=JOB_TIMEOUT_SECONDS)
            result = _last_json(r.stdout)
            if result is None:
                logging.error("%s/%s exit %s\nstdout:%s\nstderr:%s", service, command, r.returncode, r.stdout, r.stderr)
                result = {"success": False, "msg": f"{command}.py exited {r.returncode} without a JSON result; see the web_ui journal."}
            job["result"] = result
            ok = r.returncode == 0 and result.get("success", True) is not False
            job["state"] = "done" if ok else "failed"
        except subprocess.TimeoutExpired:
            job["state"], job["result"] = "failed", {"success": False, "msg": "timed out"}
        except Exception:
            logging.exception("job %s failed", job["id"])
            job["state"], job["result"] = "failed", {"success": False, "msg": "could not run the command; see the web_ui journal."}
        finally:
            job["finished"] = _now()
            lock.release()
            audit("finished", job["user"], service, command, {"job": job["id"], "state": job["state"]})

    def get(self, job_id):
        return self._jobs.get(job_id)

    def recent(self):
        return list(reversed(self._jobs.values()))


def _last_json(stdout):
    for line in reversed(stdout.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def audit(action, user, service, command, detail=None):
    entry = {"time": _now(), "user": user, "action": action, "service": service,
             "command": command, "detail": detail or {}}
    try:
        os.makedirs(os.path.dirname(wu.audit_filename), exist_ok=True)
        with open(wu.audit_filename, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        logging.exception("could not write audit log")


def read_audit(limit=100):
    try:
        with open(wu.audit_filename) as f:
            lines = f.readlines()[-limit:]
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


# ------------------------------------------------------------------ sessions

class Sessions:
    def __init__(self, secret):
        if not secret:
            raise ValueError("web_ui needs MF_WEB_UI_SECRET")
        self._key = secret.encode()

    def make(self, user, admin):
        body = base64.urlsafe_b64encode(json.dumps(
            {"u": user, "a": bool(admin), "exp": int(time.time()) + SESSION_SECONDS}).encode()).decode()
        return body + "." + self._sig(body)

    def read(self, value):
        try:
            body, sig = value.rsplit(".", 1)
            if not hmac.compare_digest(sig, self._sig(body)):
                return None
            data = json.loads(base64.urlsafe_b64decode(body.encode()))
            return data if data.get("exp", 0) > time.time() else None
        except Exception:
            return None

    def _sig(self, body):
        return hmac.new(self._key, body.encode(), hashlib.sha256).hexdigest()


def grafana_login(username, password):
    """Grafana /api/user for these credentials, or None if they're wrong."""
    try:
        r = requests.get(GRAFANA_API + "/user", auth=(username, password), verify=False, timeout=10)
    except requests.RequestException:
        logging.exception("Grafana login check failed")
        raise HTTPException(503, "Grafana is not reachable; is Prometheus/Grafana running?")
    return r.json() if r.status_code == 200 else None


class LoginRequest(_Strict):
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=500)


# ------------------------------------------------------------------ app

def create_app(secret):
    sessions = Sessions(secret)
    jobs = Jobs()
    app = FastAPI(title="MF web UI", docs_url=None, redoc_url=None, openapi_url=None)

    def current_user(request: Request):
        s = sessions.read(request.cookies.get(SESSION_COOKIE, ""))
        if not s:
            raise HTTPException(401, "Not logged in")
        return s

    def csrf(request: Request):
        if request.headers.get("x-mf-requested") != "1":
            raise HTTPException(403, "Missing X-MF-Requested header")

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/")
    def index():
        return FileResponse(os.path.join(STATIC_DIR, "index.html"),
                            headers={"Cache-Control": "no-store",
                                     "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'",
                                     "X-Content-Type-Options": "nosniff"})

    @app.get("/app.js")
    def app_js():
        return FileResponse(os.path.join(STATIC_DIR, "app.js"), media_type="text/javascript",
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/login", dependencies=[Depends(csrf)])
    def login(body: LoginRequest, response: Response):
        user = grafana_login(body.username, body.password)
        if not user:
            time.sleep(1)
            audit("login_failed", body.username, "", "")
            raise HTTPException(401, "Wrong Grafana username or password")
        admin = bool(user.get("isGrafanaAdmin"))
        response.set_cookie(SESSION_COOKIE, sessions.make(user.get("login", body.username), admin),
                            max_age=SESSION_SECONDS, path=COOKIE_PATH, secure=True, httponly=True, samesite="strict")
        audit("login", user.get("login", body.username), "", "")
        return {"user": user.get("login", body.username), "admin": admin}

    @app.post("/api/logout", dependencies=[Depends(csrf)])
    def logout(response: Response):
        response.delete_cookie(SESSION_COOKIE, path=COOKIE_PATH)
        return {"ok": True}

    @app.get("/api/session")
    def session(user=Depends(current_user)):
        return {"user": user["u"], "admin": user["a"]}

    @app.get("/api/services")
    def services(user=Depends(current_user)):
        states = _docker_states()
        out = []
        for name, spec in SERVICES.items():
            out.append({"name": name, "label": spec["label"], "description": spec["description"],
                        "panel": spec.get("panel", False),
                        "commands": [c for c, (_, admin_only) in spec["commands"].items()
                                     if c != "info" and (user["a"] or not admin_only)],
                        **service_status(name, spec, states)})
        return out

    @app.post("/api/services/{service}/{command}", dependencies=[Depends(csrf)])
    async def run_command(service: str, command: str, request: Request, user=Depends(current_user)):
        spec = SERVICES.get(service)
        if not spec or command not in spec["commands"]:
            raise HTTPException(404, "Unknown service or command")
        model, admin_only = spec["commands"][command]
        if admin_only and not user["a"]:
            raise HTTPException(403, "Needs a Grafana server admin")
        try:
            raw = await request.json() if await request.body() else {}
            data = model.model_validate(raw).model_dump(exclude_none=True)
        except ValueError as e:
            raise HTTPException(422, _validation_message(e))
        if command != "info":
            audit("run", user["u"], service, command, data)
        job = jobs.start(service, command, data, user["u"])
        return {"job_id": job["id"]}

    @app.get("/api/jobs")
    def list_jobs(user=Depends(current_user)):
        return jobs.recent()

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str, user=Depends(current_user)):
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "No such job")
        return job

    @app.get("/api/prometheus/settings")
    def prometheus_settings(user=Depends(current_user)):
        try:
            with open(PROMETHEUS_INSTALL_VARS) as f:
                v = json.load(f)
        except (OSError, ValueError):
            v = {}
        return {"scrape_interval": v.get("prometheus_scrape_interval", "30s"),
                "evaluation_interval": v.get("prometheus_evaluation_interval", "30s"),
                "retention_time": v.get("prometheus_retention_time", "15d")}

    @app.get("/api/audit")
    def get_audit(user=Depends(current_user)):
        return read_audit()

    return app


def _validation_message(e):
    errors = getattr(e, "errors", None)
    if callable(errors):
        return "; ".join(f"{'.'.join(str(p) for p in err.get('loc', ()))}: {err.get('msg')}" for err in errors())
    return "invalid request body"


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    secret = os.environ.get("MF_WEB_UI_SECRET")
    if not secret:
        sys.exit("[web_ui] MF_WEB_UI_SECRET is not set (create.py writes it). Refusing to start.")

    import uvicorn

    os.makedirs(wu.SOCKET_DIR, exist_ok=True)
    if os.path.exists(wu.SOCKET_PATH):
        os.remove(wu.SOCKET_PATH)
    print(f"[web_ui] listening on unix:{wu.SOCKET_PATH} (nginx serves it at /mf/)")
    # uvicorn makes the socket 0666 so the nginx container's worker can connect.
    uvicorn.run(create_app(secret), uds=wu.SOCKET_PATH, proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
