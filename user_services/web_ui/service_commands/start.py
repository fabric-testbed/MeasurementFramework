# Start the web_ui systemd service.

import logging
import os
import subprocess

import _logsetup
import web_ui_utilities as wu


def main():
    _logsetup.setup("start")
    if not os.path.exists(wu.UNIT_PATH):
        ret_val = {"success": False, "msg": "web_ui has not been created yet. Use mflib.create('web_ui') first."}
    else:
        r = subprocess.run(["sudo", "systemctl", "start", wu.SERVICE_NAME], capture_output=True, text=True)
        ret_val = {"success": r.returncode == 0,
                   "msg": "web_ui started." if r.returncode == 0 else f"Failed to start {wu.SERVICE_NAME}: {r.stderr.strip()}"}
    logging.info(ret_val)
    print(wu.get_json_string(ret_val))


if __name__ == "__main__":
    main()
