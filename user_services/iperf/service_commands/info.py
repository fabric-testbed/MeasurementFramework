# iperf3 test list and results.
# data: {"refresh": true} first polls the client nodes of unfinished tests
# (uses ansible, a few seconds); without it, returns what is already known.

import logging
import os

import iperf_utilities as iu


def main():
    os.makedirs(os.path.join(iu.this_service_dir, "log"), exist_ok=True)
    logging.basicConfig(filename=os.path.join(iu.this_service_dir, "log", "info.log"),
                        format="%(asctime)s %(levelname)-8s %(message)s", level="INFO")
    data = iu.get_data()
    runs = iu.load_runs()
    ret_val = {"success": True, "msg": ""}
    if data.get("refresh"):
        ok, recap = iu.poll(runs)
        iu.save_runs(runs)
        if not ok:
            ret_val["msg"] = "Could not reach every client node; some results may be missing."
            ret_val["play_recap"] = recap
    nodes = iu.node_list()
    if len(nodes) < 2:
        ret_val["msg"] = (ret_val["msg"] + " Need at least two experiment nodes in hosts.ini to run iperf3.").strip()
    ret_val["nodes"] = nodes
    ret_val["runs"] = list(reversed(runs))
    print(iu.get_json_string(ret_val))


if __name__ == "__main__":
    main()
