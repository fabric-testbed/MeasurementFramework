# Stop the web_ui systemd service (keeps its configuration).
# Not offered in the web UI itself, since it would cut the page off.

import logging
import subprocess

import _logsetup
import web_ui_utilities as wu


def main():
    _logsetup.setup("stop")
    r = subprocess.run(["sudo", "systemctl", "stop", wu.SERVICE_NAME], capture_output=True, text=True)
    ret_val = {"success": r.returncode == 0,
               "msg": "web_ui stopped." if r.returncode == 0 else f"Failed to stop {wu.SERVICE_NAME}: {r.stderr.strip()}"}
    logging.info(ret_val)
    print(wu.get_json_string(ret_val))


if __name__ == "__main__":
    main()
