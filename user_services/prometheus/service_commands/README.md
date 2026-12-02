# Prometheus Service
Prometheus provides the metric monitoring for a Fabric Experiment.

Calling create will install prometheus, grafana and various exporters.

To connect to grafana, use tunnel.

ssh -L 10010:localhost:443 -F <your fabric bastion config path> -i <your slice private key> <vm username>@<vm ip>

Then browse to https://localhost:10010/grafana/login
Use the password ?  
You may need to retype the port number after accepting self signed cert.

## Commands

| Command | Effect |
|---|---|
| create | Installs Prometheus, Grafana, nginx and the exporters (ansible). |
| update | Re-runs the install with new settings. data: `{"settings": {"scrape_interval": "30s", "evaluation_interval": "30s", "retention_time": "15d"}}`, each key optional. With no settings it re-applies the current install, which is how an older meas node picks up template changes. Takes a few minutes; data is kept. |
| start / stop | Starts or stops Prometheus and the exporters (`docker compose`). Grafana and nginx keep running, so the web_ui page stays usable. |
| info | Credentials; see `info.py` for the `get` keys. |

The same settings and buttons are on the web_ui page at `https://<meas node>/mf/`.

