# Stop Prometheus and its exporters. Data and config are kept; start.py
# brings them back. nginx and Grafana keep running so the MF web_ui (served
# at /mf/, logins checked by Grafana) stays usable; see prom_compose.py.

import prom_compose

if __name__ == "__main__":
    prom_compose.run("stop")
