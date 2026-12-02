# Shared helpers for the web_ui service scripts (create/start/stop/info/remove)
# and for server.py.

import glob
import json
import os
import secrets
import subprocess
import sys
import tempfile

home_base = "/home/mfuser"
services_dir = os.path.join(home_base, "services")
this_service_dir = os.path.dirname(os.path.realpath(__file__))

data_filename = os.path.join(services_dir, "web_ui", "data", "data.json")
config_filename = os.path.join(services_dir, "web_ui", "data", "config.json")
audit_filename = os.path.join(services_dir, "web_ui", "log", "audit.log")

SERVICE_NAME = "mf-web-ui"
UNIT_PATH = f"/etc/systemd/system/{SERVICE_NAME}.service"
ENV_FILE_PATH = "/etc/mflib/web-ui.env"
SERVER_SCRIPT = os.path.join(this_service_dir, "server.py")
REQUIREMENTS_FILE = os.path.join(this_service_dir, "requirements.txt")

# nginx (in the Prometheus docker stack) bind-mounts this directory and
# proxies https://<meas node>/mf/ to the socket. Must match web_ui_socket_dir
# in the fabric_experiment ansible role's defaults/main.yml.
SOCKET_DIR = os.environ.get("MF_WEB_UI_SOCKET_DIR", "/opt/fabric_prometheus/web_ui_run")
SOCKET_PATH = os.path.join(SOCKET_DIR, "web_ui.sock")


def get_data():
    try:
        with open(data_filename) as f:
            return json.load(f)
    except Exception:
        return {}


def get_json_string(data):
    try:
        return json.dumps(data, default=str)
    except Exception as e:
        return json.dumps({"json_error": "Data was unable to be converted to a JSON string",
                           "json_exception": type(e).__name__})


def get_saved_config():
    try:
        with open(config_filename) as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    os.makedirs(os.path.dirname(config_filename), exist_ok=True)
    with open(config_filename, "w") as f:
        json.dump(cfg, f)
    os.chmod(config_filename, 0o600)


def new_secret():
    return secrets.token_hex(32)


def _run(cmd, check=True):
    return subprocess.run(cmd, check=check, capture_output=True, text=True)


def _needs_break_system_packages():
    return bool(glob.glob("/usr/lib/python3*/EXTERNALLY-MANAGED")
                + glob.glob("/usr/lib64/python3*/EXTERNALLY-MANAGED"))


def install_requirements():
    cmd = ["sudo", "pip3", "install", "-q", "--ignore-installed", "-r", REQUIREMENTS_FILE]
    if _needs_break_system_packages():
        cmd.append("--break-system-packages")
    _run(cmd)


def prepare_socket_dir():
    # Normally created by the prometheus ansible role; create it here too in
    # case web_ui is created first (nginx picks it up once prometheus runs).
    _run(["sudo", "mkdir", "-p", SOCKET_DIR])
    _run(["sudo", "chown", "mfuser:mfuser", SOCKET_DIR])
    _run(["sudo", "chmod", "755", SOCKET_DIR])


def install_and_start_systemd_service(secret):
    # The session-signing secret goes in a root/mfuser-only EnvironmentFile,
    # not on the command line, so it doesn't show up in `ps`.
    env_text = f"MF_WEB_UI_SECRET={secret}\nMF_WEB_UI_SOCKET_DIR={SOCKET_DIR}\n"
    unit_text = "\n".join([
        "[Unit]",
        "Description=MeasurementFramework web UI (landing page and service controls)",
        "After=network-online.target docker.service",
        "Wants=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        f"EnvironmentFile={ENV_FILE_PATH}",
        f"WorkingDirectory={this_service_dir}",
        f"ExecStart={sys.executable} {SERVER_SCRIPT}",
        "Restart=on-failure",
        "RestartSec=5",
        "User=mfuser",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
    ]) + "\n"

    paths = []
    try:
        for text, suffix in ((env_text, ".env"), (unit_text, ".service")):
            with tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False) as f:
                f.write(text)
                paths.append(f.name)
        tmp_env, tmp_unit = paths
        _run(["sudo", "mkdir", "-p", os.path.dirname(ENV_FILE_PATH)])
        _run(["sudo", "cp", tmp_env, ENV_FILE_PATH])
        _run(["sudo", "chmod", "600", ENV_FILE_PATH])
        _run(["sudo", "chown", "mfuser:mfuser", ENV_FILE_PATH])
        _run(["sudo", "cp", tmp_unit, UNIT_PATH])
        _run(["sudo", "systemctl", "daemon-reload"])
        _run(["sudo", "systemctl", "enable", SERVICE_NAME])
        _run(["sudo", "systemctl", "restart", SERVICE_NAME])
    finally:
        for p in paths:
            os.remove(p)


def is_active():
    return subprocess.run(["systemctl", "is-active", "--quiet", SERVICE_NAME]).returncode == 0


def check_socket():
    """(ok, detail): web_ui answering on its unix socket."""
    r = subprocess.run(["curl", "-sf", "--unix-socket", SOCKET_PATH, "http://localhost/healthz"],
                       capture_output=True, text=True)
    return r.returncode == 0, (r.stdout or r.stderr or f"curl exited {r.returncode}").strip()


def check_nginx():
    """(ok, http_code): nginx proxying https://localhost/mf/ to web_ui."""
    r = subprocess.run(["curl", "-sk", "-o", "/dev/null", "-w", "%{http_code}",
                        "https://localhost/mf/healthz"], capture_output=True, text=True)
    code = r.stdout.strip()
    return code == "200", code
