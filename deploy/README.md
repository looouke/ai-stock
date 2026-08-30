# LAN deployment with 1Panel OpenResty

This deployment runs every service inside the target server's WSL instance.
OpenResty is the only service exposed to the LAN. It serves `apps/web` and
proxies `/api/` to FastAPI on the loopback interface.

## Server layout

```
/opt/ai-stock                 application release
/opt/ai-stock/services/api/data  persistent SQLite and content data
/etc/ai-stock/api.env         API environment
/etc/ai-stock/bridge.env      Hermes Bridge environment
```

Do not publish ports 8101 or 8601 to the LAN.

## Initial install in the WSL terminal

```bash
sudo mkdir -p /opt/ai-stock /etc/ai-stock
sudo chown -R "$USER":"$USER" /opt/ai-stock
# Upload/extract the project to /opt/ai-stock, then:
cd /opt/ai-stock/services/api
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cd /opt/ai-stock/api-bridge
python3 -m venv .venv
sudo cp /opt/ai-stock/deploy/examples/api.env /etc/ai-stock/api.env
sudo cp /opt/ai-stock/deploy/examples/bridge.env /etc/ai-stock/bridge.env
sudo cp /opt/ai-stock/deploy/systemd/ai-stock-bridge.service /etc/systemd/system/
sudo cp /opt/ai-stock/deploy/systemd/ai-stock-api.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ai-stock-bridge ai-stock-api
curl http://127.0.0.1:8601/health
curl http://127.0.0.1:8101/health
```

Verify `command -v hermes` before starting the bridge. If Hermes was installed
only for a different Linux user, install it for the service user or place its
absolute command path in `/etc/ai-stock/bridge.env`.

## 1Panel OpenResty

Create a static website in OpenResty with root `/opt/ai-stock/apps/web`, then
replace its server configuration with `deploy/openresty/ai-stock.conf` and
reload OpenResty. The server should listen on port 80. Browse the application
at `http://192.168.1.23/`.

The API has no CORS requirement in this topology because browser requests use
the same origin. Confirm browser developer tools show `/api/...`, never
`127.0.0.1:8101`.
