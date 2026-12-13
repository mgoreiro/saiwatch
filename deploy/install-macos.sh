#!/usr/bin/env bash
# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
# Instala saiwatch como servicio (launchd) en macOS.
# Uso: desde la carpeta saiwatch ya copiada en la Mac del SAI:  ./deploy/install-macos.sh
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HOME/.local/share/saiwatch"
CONF_DIR="$HOME/.config/saiwatch"
CONF="$CONF_DIR/config.ini"
PLIST="$HOME/Library/LaunchAgents/com.saiwatch.plist"
LOG="$HOME/Library/Logs/saiwatch.log"
PY="$(command -v python3 || true)"

[ -n "$PY" ] || { echo "Falta python3 (xcode-select --install)"; exit 1; }

echo "== 1/4 Comprobando que se ve el SAI =="
if (cd "$SRC" && "$PY" -m saiwatch --check); then
  :
else
  echo
  echo "No se detecta el SAI. Si 'pmset -g batt' no lo lista, instala NUT:"
  echo "  brew install nut   (y configura ups.conf con driver usbhid-ups)"
  read -r -p "¿Continuar de todos modos? [s/N] " a
  [[ "$a" =~ ^[sSyY]$ ]] || exit 1
fi

echo "== 2/4 Copiando programa a $DEST =="
mkdir -p "$DEST" "$CONF_DIR" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
rm -rf "$DEST/saiwatch"
cp -R "$SRC/saiwatch" "$DEST/saiwatch"

echo "== 3/4 Configuración =="
if [ -f "$CONF" ]; then
  echo "Ya existe $CONF; no se modifica."
else
  read -r -s -p "Token del bot (de @BotFather; no se muestra): " TOKEN; echo
  read -r -p "Tu chat id (vacío = lo obtienes luego con /id): " CHAT
  cp "$SRC/config.example.ini" "$CONF"
  sed -i '' "s|^token =.*|token = $TOKEN|; s|^allowed_chat_ids =.*|allowed_chat_ids = $CHAT|" "$CONF"
  chmod 600 "$CONF"
fi

echo "== 4/4 Instalando servicio =="
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>com.saiwatch</string>
    <key>ProgramArguments</key>
    <array>
        <string>$PY</string><string>-m</string><string>saiwatch</string>
        <string>-c</string><string>$CONF</string>
    </array>
    <key>WorkingDirectory</key><string>$DEST</string>
    <key>EnvironmentVariables</key>
    <dict><key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><true/>
    <key>StandardOutPath</key><string>$LOG</string>
    <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)/com.saiwatch" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"

echo
echo "Listo. Log: $LOG"
echo "Escribe /id a tu bot; si no pusiste chat id, añádelo en $CONF y ejecuta:"
echo "  launchctl kickstart -k gui/$(id -u)/com.saiwatch"
echo "Nota: es un LaunchAgent, funciona con la sesión del usuario iniciada."
