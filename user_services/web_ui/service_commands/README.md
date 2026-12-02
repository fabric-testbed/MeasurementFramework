# web_ui

A landing page for the meas node, served by the Prometheus stack's nginx at
`https://<meas node>/mf/`. From it you can:

- see the state of each MF service, and start or stop Prometheus, ELK and the
  meas node API;
- change Prometheus' scrape interval, rule evaluation interval and data
  retention (runs `prometheus/update.py`);
- start and stop iperf3 tests between experiment nodes and see their results
  (runs the `iperf` service);
- open the Grafana dashboards;
- see who did what (the action log, also in `log/audit.log`).

## Opening the page

- **mfportal:** the same proxied port as Grafana, path `/mf/`.
- **mflib, slice mode:** open the Grafana SSH tunnel, then browse to `/mf/` on it:

  ```python
  mf.grafana_tunnel_local_port = 10010
  print(mf.grafana_tunnel)   # run this ssh command on your own machine
  print(mf.web_ui_url)       # https://localhost:10010/mf/
  ```

Log in with a Grafana account on that meas node. Any Grafana user can view;
starting, stopping and changing things needs a Grafana server admin (the
`admin` account from `mf.info("prometheus", ...)` or mfportal).

## How it works

- `server.py` is a FastAPI app run as the `mf-web-ui` systemd service (user
  mfuser). It listens on a unix socket in `/opt/fabric_prometheus/web_ui_run/`,
  which the nginx container bind-mounts, so it has no TCP port of its own.
- Every button runs `/home/mfuser/services/<service>/<command>.py` with a
  validated `data/data.json`, exactly like mflib's create/start/stop/update/info.
  The allowed (service, command) pairs and their data models are the
  `SERVICES` table in `server.py`. Nothing from a request is run as a command.
- Commands run in the background, one at a time per service; the page polls
  for the result.
- Sessions are HMAC-signed cookies (`Secure`, `HttpOnly`, `SameSite=Strict`,
  8 hours). POSTs also need an `X-MF-Requested: 1` header.

## Commands

| Command | Effect |
|---|---|
| create | Installs requirements, writes `/etc/mflib/web-ui.env` (session secret) and the systemd unit, starts it, and checks nginx serves `/mf/`. |
| start / stop | `systemctl start/stop mf-web-ui`. |
| info | Whether it is created and running, and whether nginx proxies `/mf/`. |
| remove | Removes the unit, env file and config. A later create logs everyone out. |

If `create` reports that nginx is not serving `/mf/`, Prometheus was set up by
an older MeasurementFramework: run `mf.update("prometheus")` to re-apply its
install with the `/mf/` location.

Logs: `journalctl -u mf-web-ui` and `log/*.log` in this service directory.
