# Helpers for the iperf service: run iperf3 tests between experiment nodes.
#
# Each test is a pair of transient systemd units started over ansible:
#   server node: mf-iperf-<run_id>-server   iperf3 -s -1 (one test, then exits)
#   client node: mf-iperf-<run_id>-client   iperf3 -c <server ip> -J > /var/tmp/mf-iperf-<run_id>.json
# so stop is `systemctl stop`, and nothing outlives the test. Runs are kept in
# data/runs.json on the meas node; info.py fetches the client's JSON report
# and summarizes it.
#
# Every value that reaches a node is checked here first: node names must be
# in hosts.ini, the server IP must be one of that node's addresses, and the
# numbers have fixed limits. The playbooks use argv lists, never a shell.

import ipaddress
import json
import logging
import os
import re
import secrets
import subprocess
import time
from datetime import datetime, timezone

home_base = "/home/mfuser"
services_dir = os.path.join(home_base, "services")
this_service_dir = os.path.join(services_dir, "iperf")
data_filename = os.path.join(this_service_dir, "data", "data.json")
runs_filename = os.path.join(this_service_dir, "data", "runs.json")
results_dir = os.path.join(this_service_dir, "results")
vars_dir = os.path.join(this_service_dir, "files")
hosts_ini = os.path.join(services_dir, "common", "hosts.ini")
playbook_exe = os.path.join(home_base, ".local", "bin", "ansible-playbook")
key_file = os.path.join(home_base, ".ssh", "mfuser_private_key")

# Same topology sources as route_flow (see route_flow_utils.load_topology),
# plus route_flow's saved copy of the last topology it used.
route_flow_dir = os.path.join(services_dir, "route_flow")
topology_sources = [
    os.path.join(route_flow_dir, "data", "data.json"),
    os.path.join(route_flow_dir, "topology.json"),
    os.path.join(home_base, "registered_slice.json"),
]

PORT_MIN, PORT_MAX = 5201, 5299
MAX_DURATION = 600
MAX_PARALLEL = 16
MAX_KEEP_RUNS = 50
NODE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
BANDWIDTH_RE = re.compile(r"^\d+(\.\d+)?[KMG]?$")
RUN_ID_RE = re.compile(r"^[0-9a-z-]{1,40}$")
FINAL_STATES = ("done", "failed", "stopped")


def get_json_string(data):
    return json.dumps(data, default=str)


def get_data():
    try:
        with open(data_filename) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- nodes

def inventory_nodes():
    """{name: ansible_host} for hosts.ini's [Experiment_Nodes]."""
    nodes, section = {}, None
    try:
        with open(hosts_ini) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith(("#", ";")):
                    continue
                if line.startswith("["):
                    section = line.strip("[]")
                    continue
                if section != "Experiment_Nodes":
                    continue
                parts = line.split()
                host = next((p.split("=", 1)[1] for p in parts[1:] if p.startswith("ansible_host=")), "")
                nodes[parts[0]] = host
    except OSError:
        pass
    return nodes


def load_topology():
    for path in topology_sources:
        data = _read_json(path) or {}
        topo = data.get("experiment_topology") if "experiment_topology" in data else (data if "nodes" in data else None)
        if topo and topo.get("nodes"):
            return topo
    return None


def node_list():
    """[{name, ips: [{ip, network}]}] for every experiment node ansible can reach."""
    inv = inventory_nodes()
    topo = load_topology() or {}
    by_name = {n.get("name"): n for n in topo.get("nodes", [])}
    out = []
    for name in sorted(inv):
        ifaces = [{"ip": i["ip"], "network": i.get("network", "")}
                  for i in by_name.get(name, {}).get("ifaces", []) if i.get("ip")]
        out.append({"name": name, "ips": ifaces, "meas_ip": inv[name]})
    return out


def pick_server_ip(client, server, network=None):
    """(ip, note). Prefers a server address on an experiment network the client is also on."""
    nodes = {n["name"]: n for n in node_list()}
    c, s = nodes[client], nodes[server]
    if not s["ips"]:
        return s["meas_ip"], ("No experiment topology for this slice, so the test runs over the "
                              "measurement network instead of an experiment network.")
    client_nets = {i["network"] for i in c["ips"] if i["network"]}
    candidates = [i for i in s["ips"] if (not network or i["network"] == network)]
    shared = [i for i in candidates if i["network"] in client_nets]
    if shared:
        return shared[0]["ip"], f"Using {server}'s address on {shared[0]['network']}."
    if network:
        raise ValueError(f"{client} and {server} are not both on network {network}.")
    raise ValueError(f"{client} and {server} share no experiment network.")


# ---------------------------------------------------------------- validation

def validate_start(data):
    """Normalized start parameters, or raises ValueError."""
    allowed = {"client", "server", "protocol", "duration", "parallel", "bandwidth", "reverse", "network"}
    extra = set(data) - allowed
    if extra:
        raise ValueError(f"unknown fields: {', '.join(sorted(extra))}")
    inv = inventory_nodes()
    p = {}
    for role in ("client", "server"):
        name = data.get(role)
        if not isinstance(name, str) or not NODE_NAME_RE.fullmatch(name) or name not in inv:
            raise ValueError(f"{role} must be one of the experiment nodes: {', '.join(sorted(inv)) or 'none found in hosts.ini'}")
        p[role] = name
    if p["client"] == p["server"]:
        raise ValueError("client and server must be different nodes")
    p["protocol"] = data.get("protocol", "tcp")
    if p["protocol"] not in ("tcp", "udp"):
        raise ValueError("protocol must be tcp or udp")
    p["duration"] = _int_in(data.get("duration", 10), "duration", 1, MAX_DURATION)
    p["parallel"] = _int_in(data.get("parallel", 1), "parallel", 1, MAX_PARALLEL)
    bw = data.get("bandwidth")
    if bw not in (None, ""):
        if not isinstance(bw, str) or not BANDWIDTH_RE.fullmatch(bw):
            raise ValueError("bandwidth must look like 500K, 100M or 1G")
        p["bandwidth"] = bw
    p["reverse"] = bool(data.get("reverse", False))
    net = data.get("network")
    if net not in (None, ""):
        if not isinstance(net, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", net):
            raise ValueError("network is not a valid network name")
        p["network"] = net
    return p


def _int_in(value, name, lo, hi):
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ValueError(f"{name} must be a whole number from {lo} to {hi}")
    return value


def client_argv(p, server_ip, port):
    ipaddress.ip_address(server_ip)   # raises ValueError if it isn't an IP
    argv = ["iperf3", "-c", server_ip, "-p", str(port), "-t", str(p["duration"]),
            "-P", str(p["parallel"]), "-J"]
    if p["protocol"] == "udp":
        argv.append("-u")
    if p.get("bandwidth"):
        argv += ["-b", p["bandwidth"]]
    if p["reverse"]:
        argv.append("-R")
    return argv


# ---------------------------------------------------------------- runs

def load_runs():
    return _read_json(runs_filename) or []


def save_runs(runs):
    runs = runs[-MAX_KEEP_RUNS:]
    os.makedirs(os.path.dirname(runs_filename), exist_ok=True)
    tmp = runs_filename + ".tmp"
    with open(tmp, "w") as f:
        json.dump(runs, f, indent=1)
    os.replace(tmp, runs_filename)


def new_run_id():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)


def free_port(runs):
    used = {r.get("port") for r in runs if r.get("state") not in FINAL_STATES}
    for port in range(PORT_MIN, PORT_MAX + 1):
        if port not in used:
            return port
    raise ValueError("too many iperf tests running; stop some first")


def summarize(report, protocol):
    """Short summary of an iperf3 -J report."""
    if not isinstance(report, dict):
        return {"error": "no report"}
    if report.get("error"):
        return {"error": str(report["error"])[:300]}
    end = report.get("end", {})
    if protocol == "udp":
        s = end.get("sum", {})
        return {"protocol": "udp", "bits_per_second": s.get("bits_per_second"),
                "jitter_ms": s.get("jitter_ms"), "lost_percent": s.get("lost_percent")}
    sent, recv = end.get("sum_sent", {}), end.get("sum_received", {})
    return {"protocol": "tcp", "sent_bits_per_second": sent.get("bits_per_second"),
            "received_bits_per_second": recv.get("bits_per_second"), "retransmits": sent.get("retransmits")}


# ---------------------------------------------------------------- ansible

def run_playbook(name, extra_vars, logger=None):
    """(ok, recap). Runs <name>.yml from this service dir with a vars file."""
    os.makedirs(vars_dir, exist_ok=True)
    vars_file = os.path.join(vars_dir, f"{name}_vars.json")
    with open(vars_file, "w") as f:
        json.dump(extra_vars, f)
    env = dict(os.environ, ANSIBLE_HOST_KEY_CHECKING="False", ANSIBLE_SSH_RETRIES="5",
               ANSIBLE_CONFIG=os.path.join(services_dir, "common", "ansible.cfg"))
    cmd = [playbook_exe, "-i", hosts_ini, "--key-file", key_file,
           os.path.join(this_service_dir, f"{name}.yml"), "--extra-vars", f"@{vars_file}"]
    (logger or logging).info(cmd)
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300)
    (logger or logging).info(r.stdout)
    if r.stderr:
        (logger or logging).warning(r.stderr)
    recap = r.stdout[r.stdout.rfind("PLAY RECAP"):] if "PLAY RECAP" in r.stdout else r.stdout[-1500:]
    return r.returncode == 0, recap.strip()


def unit_names(run_id):
    return [f"mf-iperf-{run_id}-server", f"mf-iperf-{run_id}-client"]


def output_path(run_id):
    return f"/var/tmp/mf-iperf-{run_id}.json"


def poll(runs, logger=None):
    """Updates non-final runs in place from their client nodes. Returns (ok, recap)."""
    active = [r for r in runs if r.get("state") not in FINAL_STATES]
    if not active:
        return True, ""
    by_client = {}
    for r in active:
        by_client.setdefault(r["params"]["client"], []).append(r["id"])
    os.makedirs(results_dir, exist_ok=True)
    ok, recap = run_playbook("iperf_status", {
        "iperf_clients": sorted(by_client), "iperf_runs_by_client": by_client,
        "iperf_results_dir": results_dir}, logger)
    states = {}
    for client in by_client:
        states.update(_read_json(os.path.join(results_dir, f"{client}.states.json")) or {})
    for r in active:
        unit_state = states.get(r["id"])
        report = _read_json(os.path.join(results_dir, f"{r['id']}.json"))
        if unit_state == "active":
            r["state"] = "running"
        elif report:
            r["result"] = summarize(report, r["params"]["protocol"])
            r["state"] = "failed" if "error" in r["result"] else "done"
            r["finished"] = now_iso()
        elif unit_state is not None and time.time() > r.get("started_ts", 0) + r["params"]["duration"] + 120:
            r["state"], r["result"] = "failed", {"error": "no report from the client node"}
            r["finished"] = now_iso()
    return ok, recap
