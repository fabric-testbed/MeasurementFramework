# iperf

Runs iperf3 tests between two experiment nodes. Traffic also shows live on
the route flow dashboard; this service adds iperf3's own report (throughput,
TCP retransmits, UDP jitter and loss) and keeps a list of runs.

Each test is two transient systemd units started over ansible:
`mf-iperf-<run_id>-server` (`iperf3 -s -1`, one test then exits) on the server
node and `mf-iperf-<run_id>-client` on the client node, which writes its JSON
report to `/var/tmp/mf-iperf-<run_id>.json`. iperf3 is installed on the two
nodes if needed.

## Commands

| Command | data | Effect |
|---|---|---|
| start | `{"client": "Node1", "server": "Node2"}` plus optional `protocol` (`tcp`/`udp`), `duration` (1-600 s), `parallel` (1-16), `bandwidth` (`500K`, `100M`, `1G`), `reverse`, `network` | Starts a test. Returns `run_id`. |
| stop | `{"run_id": "..."}`, or nothing for every unfinished test | Stops the units. |
| info | `{"refresh": true}` to poll the client nodes first | Experiment nodes and the list of runs with results. |

```python
mf.start(["iperf"], data={"client": "Node1", "server": "Node2", "duration": 30})
mf.info("iperf", data={"refresh": True})
```

Node names must be in `services/common/hosts.ini` ([Experiment_Nodes]). The
server address is the server's IP on an experiment network it shares with the
client, taken from the experiment topology (route_flow's data or the portal's
registered_slice.json). Without a topology the test uses the measurement
network address, and the start message says so.

Ports 5201-5299 are used, one per running test.
