# Create the web_ui service: installs server.py's dependencies and runs it as
# the mf-web-ui systemd service on a unix socket that the Prometheus stack's
# nginx serves at https://<meas node>/mf/.

import logging
import subprocess
import time

import _logsetup
import web_ui_utilities as wu


def main():
    _logsetup.setup("create")
    ret_val = {"success": True, "msg": ""}

    cfg = wu.get_saved_config()
    if wu.is_active() and cfg.get("secret"):
        ret_val["msg"] = "web_ui is already created and running. Use mflib.info('web_ui') for details."
    else:
        secret = cfg.get("secret") or wu.new_secret()
        try:
            wu.install_requirements()
            wu.prepare_socket_dir()
            wu.save_config({"secret": secret})
            wu.install_and_start_systemd_service(secret)
        except subprocess.CalledProcessError as e:
            logging.error("create failed: %s %s", e.cmd, e.stderr)
            print(wu.get_json_string({"success": False, "msg": f"web_ui create failed at: {' '.join(e.cmd[:4])}. See web_ui/log/create.log."}))
            return
        time.sleep(3)
        ok, detail = wu.check_socket()
        if not ok:
            ret_val["success"] = False
            ret_val["msg"] = f"web_ui started but is not answering on {wu.SOCKET_PATH}: {detail}. "
        else:
            ret_val["msg"] = "web_ui created and running. "

    nginx_ok, code = wu.check_nginx()
    ret_val["nginx_proxy"] = nginx_ok
    if nginx_ok:
        ret_val["msg"] += "Open https://<meas node>/mf/ (mflib: mf.web_ui_url) and log in with a Grafana account."
    else:
        ret_val["msg"] += (f"nginx is not serving /mf/ yet (HTTP {code or 'no answer'}). If Prometheus was "
                           "installed by an older MeasurementFramework, run mflib.update('prometheus') to add it.")
    logging.info(ret_val)
    print(wu.get_json_string(ret_val))


if __name__ == "__main__":
    main()
