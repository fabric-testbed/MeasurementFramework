# Start the Prometheus stack's containers (Prometheus and the exporters).
# nginx and Grafana are not touched; see prom_compose.py.

import prom_compose

if __name__ == "__main__":
    prom_compose.run("start")
