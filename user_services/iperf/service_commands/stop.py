# Stop iperf3 tests. data: {"run_id": "..."} for one test; with no run_id
# (or {"all": true}) every test that hasn't finished is stopped.

import logging
import os

import iperf_utilities as iu


def main():
    os.makedirs(os.path.join(iu.this_service_dir, "log"), exist_ok=True)
    logging.basicConfig(filename=os.path.join(iu.this_service_dir, "log", "stop.log"),
                        format="%(asctime)s %(levelname)-8s %(message)s", level="INFO")
    data = iu.get_data()
    run_id = data.get("run_id")
    runs = iu.load_runs()
    if run_id is not None:
        if not isinstance(run_id, str) or not iu.RUN_ID_RE.fullmatch(run_id):
            print(iu.get_json_string({"success": False, "msg": "run_id is not valid"}))
            return
        targets = [r for r in runs if r["id"] == run_id]
        if not targets:
            print(iu.get_json_string({"success": False, "msg": f"no iperf test {run_id}"}))
            return
    else:
        targets = [r for r in runs if r.get("state") not in iu.FINAL_STATES]
    if not targets:
        print(iu.get_json_string({"success": True, "msg": "No iperf3 tests are running."}))
        return

    hosts = sorted({r["params"][k] for r in targets for k in ("client", "server")})
    units = [u for r in targets for u in iu.unit_names(r["id"])]
    ok, recap = iu.run_playbook("iperf_stop", {"iperf_hosts": hosts, "iperf_units": units})
    for r in targets:
        if r.get("state") not in iu.FINAL_STATES:
            r["state"], r["finished"] = "stopped", iu.now_iso()
    iu.save_runs(runs)
    ret_val = {"success": ok, "msg": f"Stopped {len(targets)} iperf3 test(s)." if ok else "Stop playbook failed.",
               "stopped": [r["id"] for r in targets]}
    if not ok:
        ret_val["play_recap"] = recap
    logging.info(ret_val)
    print(iu.get_json_string(ret_val))


if __name__ == "__main__":
    main()
