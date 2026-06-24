#!/usr/bin/env bash
set -euo pipefail

# ──────────────────────────────────────────────────
# Aura-Farm deploy script — Ubuntu / Debian
# ──────────────────────────────────────────────────
DOMAIN="${1:-smm.bot}"
USER="$(whoami)"
HOME_DIR="$HOME"
PROJECT_DIR="$HOME_DIR/Aura-Farm"

echo "==> 1. System packages"
sudo apt-get update
sudo apt-get install -y python3 python3-pip python3-venv nginx certbot python3-certbot-nginx

echo "==> 2. Python venv + dependencies"
cd "$PROJECT_DIR"
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

echo "==> 3. Playwright Chromium"
playwright install chromium

echo "==> 4. .env file"
if [ ! -f .env ]; then
    cp .env.example .env
    echo "Created .env from template — EDIT IT: nano .env"
fi

echo "==> 5. Nginx reverse-proxy (Streamlit on port 8501)"
sudo tee /etc/nginx/sites-available/$DOMAIN <<NGINX
server {
    listen 80;
    server_name $DOMAIN;

    client_max_body_size 10m;

    location / {
        proxy_pass http://127.0.0.1:8501;
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 86400;
    }
}
NGINX

sudo ln -sf /etc/nginx/sites-available/$DOMAIN /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx

echo "==> 6. HTTPS via Let's Encrypt"
sudo certbot --nginx -d $DOMAIN --non-interactive --agree-tos -m admin@$DOMAIN || true

echo "==> 7. Systemd service for Streamlit dashboard"
sudo tee /etc/systemd/system/aura-farm.service <<SERVICE
[Unit]
Description=Aura-Farm Streamlit Dashboard
After=network.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$PROJECT_DIR
ExecStart=$PROJECT_DIR/venv/bin/streamlit run app.py --server.port 8501 --server.address 127.0.0.1
Restart=on-failure
RestartSec=5
Environment=PATH=$PROJECT_DIR/venv/bin:/usr/bin
EnvironmentFile=$PROJECT_DIR/.env

[Install]
WantedBy=multi-user.target
SERVICE

sudo systemctl daemon-reload
sudo systemctl enable aura-farm
sudo systemctl start aura-farm

echo "==> 8. Firewall"
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable 2>/dev/null || true

echo ""
echo "✔  Deploy complete!"
echo "   Dashboard: https://$DOMAIN"
echo "   Logs:      sudo journalctl -u aura-farm -f"
echo ""
echo "   IMPORTANT: Configure your .env file first!"
echo "   nano $PROJECT_DIR/.env"
