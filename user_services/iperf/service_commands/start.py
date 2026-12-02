# Start an iperf3 test between two experiment nodes.
# data: {"client": "Node1", "server": "Node2", "protocol": "tcp"|"udp", "duration": 10,
#        "parallel": 1, "bandwidth": "100M", "reverse": false, "network": "net1"}
# Only client and server are required. Returns {"run_id": ...}; info returns results.

import logging
import os
import time

import iperf_utilities as iu


def main():
    os.makedirs(os.path.join(iu.this_service_dir, "log"), exist_ok=True)
    logging.basicConfig(filename=os.path.join(iu.this_service_dir, "log", "start.log"),
                        format="%(asctime)s %(levelname)-8s %(message)s", level="INFO")
    try:
        p = iu.validate_start(iu.get_data())
        server_ip, note = iu.pick_server_ip(p["client"], p["server"], p.get("network"))
        runs = iu.load_runs()
        port = iu.free_port(runs)
        run_id = iu.new_run_id()
        argv = iu.client_argv(p, server_ip, port)
    except ValueError as e:
        print(iu.get_json_string({"success": False, "msg": str(e)}))
        return

    run = {"id": run_id, "params": p, "server_ip": server_ip, "port": port, "state": "starting",
           "started": iu.now_iso(), "started_ts": time.time(), "result": None}
    ok, recap = iu.run_playbook("iperf_start", {
        "iperf_run_id": run_id, "iperf_server": p["server"], "iperf_client": p["client"],
        "iperf_port": port, "iperf_output": iu.output_path(run_id), "iperf_client_argv": argv})
    if ok:
        run["state"] = "running"
        msg = f"iperf3 test {run_id} started: {p['client']} -> {p['server']} ({server_ip}) for {p['duration']}s. {note}"
    else:
        run["state"], run["result"] = "failed", {"error": "could not start; see iperf/log/start.log"}
        msg = f"iperf3 test {run_id} failed to start."
    runs.append(run)
    iu.save_runs(runs)
    ret_val = {"success": ok, "msg": msg, "run_id": run_id}
    if not ok:
        ret_val["play_recap"] = recap
    logging.info(ret_val)
    print(iu.get_json_string(ret_val))


if __name__ == "__main__":
    main()
