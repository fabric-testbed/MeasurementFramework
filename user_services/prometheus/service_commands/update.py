# Update the Prometheus install.
# data: {"settings": {"scrape_interval": "30s", "evaluation_interval": "30s",
#                     "retention_time": "15d"}}   (every key optional)
#
# Saves the settings in install_vars.json, re-runs the same install playbook
# as create.py (so the templates are the only source of the config), then
# makes Prometheus and nginx re-read their config files. With no settings it
# just re-applies the current install, which is also how a meas node set up
# by an older MeasurementFramework picks up template changes (e.g. the /mf/
# web_ui location in nginx). Takes a few minutes; collected data is kept.

import json
import logging
import os
import re
import subprocess

import prom_utilites as pu

home_base = "/home/mfuser"
playbook_exe = home_base + "/.local/bin/ansible-playbook"
ansible_hosts_file = home_base + "/services/common/hosts.ini"
playbook = home_base + "/mf_git/instrumentize/ansible/playbook_fabric_experiment_install_prometheus.yml"
keyfile = home_base + "/.ssh/mfuser_private_key"
install_name = "fabric_prometheus"

DURATION_RE = re.compile(r"^(\d+)(ms|s|m|h|d|w|y)$")
UNIT_SECONDS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "y": 31536000}
# setting -> (install_vars key, min seconds, max seconds)
SETTINGS = {
    "scrape_interval": ("prometheus_scrape_interval", 5, 600),
    "evaluation_interval": ("prometheus_evaluation_interval", 5, 600),
    "retention_time": ("prometheus_retention_time", 3600, 365 * 86400),
}


def validate(settings):
    if not isinstance(settings, dict):
        raise ValueError("settings must be a dictionary")
    unknown = set(settings) - set(SETTINGS)
    if unknown:
        raise ValueError(f"unknown settings: {', '.join(sorted(unknown))}")
    out = {}
    for name, value in settings.items():
        key, lo, hi = SETTINGS[name]
        m = DURATION_RE.fullmatch(value) if isinstance(value, str) else None
        if not m:
            raise ValueError(f"{name}: use a number and a unit, e.g. 30s, 5m, 15d")
        if not lo <= int(m.group(1)) * UNIT_SECONDS[m.group(2)] <= hi:
            raise ValueError(f"{name}: {value} is out of range")
        out[key] = value
    return out


def main():
    logging.basicConfig(filename=os.path.join(os.path.dirname(os.path.abspath(__file__)), "log", "update.log"),
                        format="%(asctime)s %(name)-8s %(levelname)-8s %(message)s",
                        datefmt="%m/%d/%Y %I:%M:%S %p", level="INFO")
    logging.info("-----Start Update Script.-----")

    if not os.path.exists(pu.install_vars_file):
        print(pu.get_json_string({"success": False, "msg": "Prometheus has not been created yet. Use mflib.create('prometheus') first."}))
        return

    try:
        new_vars = validate(pu.get_data().get("settings", {}))
    except ValueError as e:
        print(pu.get_json_string({"success": False, "msg": str(e)}))
        return

    install_vars = pu.get_install_vars()
    install_vars.update(new_vars)
    with open(pu.install_vars_file, "w") as f:
        json.dump(install_vars, f)
    logging.info("settings: %s", new_vars)

    os.environ["ANSIBLE_HOST_KEY_CHECKING"] = "False"
    os.environ["ANSIBLE_SSH_RETRIES"] = "5"
    os.environ["ANSIBLE_CONFIG"] = home_base + "/services/common/ansible.cfg"
    cmd = [playbook_exe, "-i", ansible_hosts_file, "--key-file", keyfile, "-b", playbook,
           "--extra-vars", f"@{pu.install_vars_file}"]
    logging.info(cmd)
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    pu.save_ansible_output(r.stdout, r.stderr)
    out = r.stdout.decode("utf-8")
    ret_val = {"success": r.returncode == 0, "play_recap": out[out.find("PLAY RECAP"):]}
    if r.returncode != 0:
        ret_val["msg"] = "Prometheus playbook failed; settings saved but may not be applied. See prometheus/ansible_out."
        print(pu.get_json_string(ret_val))
        return

    # docker compose recreated any container whose definition changed (e.g.
    # retention). Config files are bind mounts, so tell the running
    # processes to re-read them.
    for reload_cmd in (["sudo", "docker", "kill", "-s", "HUP", f"{install_name}-prometheus"],
                       ["sudo", "docker", "exec", f"{install_name}-nginx", "nginx", "-s", "reload"]):
        rr = subprocess.run(reload_cmd, capture_output=True, text=True)
        if rr.returncode != 0:
            logging.warning("%s: %s", reload_cmd, rr.stderr)

    applied = ", ".join(f"{k}={v}" for k, v in pu.get_data().get("settings", {}).items())
    ret_val["msg"] = f"Prometheus updated{': ' + applied if applied else ''}."
    ret_val["settings"] = {name: install_vars.get(key) for name, (key, _, _) in SETTINGS.items()}
    logging.info(ret_val["msg"])
    print(pu.get_json_string(ret_val))


if __name__ == "__main__":
    main()
