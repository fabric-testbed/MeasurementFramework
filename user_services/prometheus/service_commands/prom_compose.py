# docker compose helpers for prometheus start.py / stop.py.
#
# The Prometheus stack (prometheus, grafana, blackbox, ...) is one compose
# project in /opt/fabric_prometheus. nginx and Grafana are left running: nginx
# serves the MF web_ui at /mf/, and web_ui logins are checked against Grafana,
# so stopping either would lock you out of the page used to start Prometheus
# again.

import json
import subprocess

COMPOSE_FILE = "/opt/fabric_prometheus/docker-compose.yml"
KEEP_RUNNING = {"nginx", "grafana", "grafana_renderer"}


def compose(*args):
    return subprocess.run(["sudo", "docker", "compose", "-f", COMPOSE_FILE, *args],
                          capture_output=True, text=True)


def services():
    r = compose("config", "--services")
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "docker compose config failed")
    return [s for s in r.stdout.split() if s not in KEEP_RUNNING]


def run(action):
    """action: 'start' or 'stop'. Prints the JSON result."""
    try:
        names = services()
    except (RuntimeError, OSError) as e:
        print(json.dumps({"success": False, "msg": f"Prometheus does not look installed: {e}"}))
        return
    # `up -d` rather than `start` so a container removed by hand comes back too.
    r = compose("up", "-d", *names) if action == "start" else compose("stop", *names)
    ok = r.returncode == 0
    print(json.dumps({
        "success": ok,
        "msg": (f"Prometheus stack {'started' if action == 'start' else 'stopped'} ({', '.join(names)})."
                if ok else f"docker compose {action} failed: {r.stderr.strip()[-500:]}"),
    }))
