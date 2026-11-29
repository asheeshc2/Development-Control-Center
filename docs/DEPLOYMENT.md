## Deployment services

The Control Center API and dashboard are installed as systemd services and enabled at boot:

- control-center-api.service — Python API on port 8788, reads data/control-center.env, connects to PostgreSQL, starts the Hermes polling/usage and n8n outbox workers.
- control-center-web.service — static dashboard on port 8080.

Unit files are versioned under deploy/systemd/. Install/update them with:

    sudo cp deploy/systemd/control-center-*.service /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable --now control-center-api.service control-center-web.service

The API service waits for Docker and uses restart-on-failure. PostgreSQL and n8n containers have their own Docker restart policies.
