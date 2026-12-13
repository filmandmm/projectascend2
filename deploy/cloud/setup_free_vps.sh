#!/usr/bin/env bash
# One-command 24/7 $0/month Always-Free Linux VPS setup (Oracle Cloud Free Tier / GCP e2-micro)
set -euo pipefail

APP_DIR="${APP_DIR:-$HOME/projectascend2}"
REPO_URL="${REPO_URL:-https://github.com/filmandmm/projectascend2.git}"

if ! command -v docker >/dev/null 2>&1; then
  echo "Installing Docker..."
  curl -fsSL https://get.docker.com | sh
  sudo usermod -aG docker "$USER" || true
fi

if [ ! -d "$APP_DIR" ]; then
  git clone "$REPO_URL" "$APP_DIR"
else
  git -C "$APP_DIR" pull --ff-only
fi

mkdir -p "$APP_DIR/keys"
chmod 700 "$APP_DIR/keys"

ENV_FILE="$APP_DIR/keys/ascend.env"
if [ ! -f "$ENV_FILE" ]; then
  GEN_PASS="$(openssl rand -base64 18 | tr -dc 'A-Za-z0-9' | head -c 20)"
  GEN_SECRET="$(openssl rand -hex 32)"
  cat > "$ENV_FILE" <<EOF
ASCEND_AUTH_USER=admin
ASCEND_AUTH_PASSWORD=${GEN_PASS}
ASCEND_AUTH_SECRET=${GEN_SECRET}
ASCEND_AUTO_REFRESH=1
ASCEND_REFRESH_INTERVAL_MINUTES=60
# Optional (set locally on the server; never commit):
# ASCEND_CANDIDATE_EMAIL=
# ASCEND_CANDIDATE_PHONE=
# GEMINI_API_KEY=
# GROQ_API_KEY=
# USAJOBS_API_KEY=
# USAJOBS_EMAIL=
# JOOBLE_API_KEY=
EOF
  chmod 600 "$ENV_FILE"
  echo "============================================================"
  echo "Generated login credentials in $ENV_FILE:"
  echo "  Username: admin"
  echo "  Password: ${GEN_PASS}"
  echo "============================================================"
fi

PUBLIC_IP="$(curl -fsSL https://api.ipify.org)"
export ASCEND_DOMAIN="${ASCEND_DOMAIN:-${PUBLIC_IP//./-}.sslip.io}"

cd "$APP_DIR/deploy/cloud"
sudo -E docker compose up -d --build

echo ""
echo "Project ASCEND 2 is LIVE 24/7 with automatic HTTPS at:"
echo "  https://${ASCEND_DOMAIN}"
