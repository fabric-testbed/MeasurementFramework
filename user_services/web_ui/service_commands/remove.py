# Stop and remove the web_ui systemd service and its config. A later
# create.py sets it up fresh with a new session secret (logs everyone out).

import logging
import os
import subprocess

import _logsetup
import web_ui_utilities as wu


def main():
    _logsetup.setup("remove")
    errors = []
    for cmd in (["sudo", "systemctl", "stop", wu.SERVICE_NAME],
                ["sudo", "systemctl", "disable", wu.SERVICE_NAME]):
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            errors.append(r.stderr.strip())
    for path in (wu.UNIT_PATH, wu.ENV_FILE_PATH, wu.SOCKET_PATH):
        subprocess.run(["sudo", "rm", "-f", path], capture_output=True, text=True)
    subprocess.run(["sudo", "systemctl", "daemon-reload"], capture_output=True, text=True)
    if os.path.exists(wu.config_filename):
        os.remove(wu.config_filename)
    ret_val = {"success": True,
               "msg": "web_ui removed." + (" Warnings: " + "; ".join(errors) if errors else "")}
    logging.info(ret_val)
    print(wu.get_json_string(ret_val))


if __name__ == "__main__":
    main()
