#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${1:-/opt/school-bot}"
RUN_HOURS="${2:-24}"

echo "[1/6] Installing system packages..."
sudo apt update
sudo apt install -y python3 python3-venv python3-pip

echo "[2/6] Preparing app directory..."
mkdir -p "$APP_DIR"
cd "$APP_DIR"

echo "[3/6] Creating virtual environment..."
python3 -m venv .venv

echo "[4/6] Installing Python dependencies..."
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/pip install -r requirements.txt

echo "[5/6] Creating one-day runner script..."
cat > run_for_24h.sh <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR"
if [[ -f ".env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi
timeout "${RUN_HOURS:-24}h" ./.venv/bin/python bot.py
EOF
chmod +x run_for_24h.sh

echo "[6/6] Starting bot for ${RUN_HOURS} hours..."
RUN_HOURS="$RUN_HOURS" nohup ./run_for_24h.sh > bot_24h.log 2>&1 &
echo "Done. Bot started in background."
echo "Log file: $APP_DIR/bot_24h.log"
