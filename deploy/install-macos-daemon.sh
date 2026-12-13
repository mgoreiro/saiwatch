#!/usr/bin/env bash
# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
# Pasa saiwatch de LaunchAgent (necesita sesión iniciada) a LaunchDaemon (arranca con el equipo).
# Requiere haber ejecutado antes install-macos.sh. Uso:  sudo ./deploy/install-macos-daemon.sh
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "Ejecuta con sudo: sudo $0"; exit 1; }
USER_NAME="${SUDO_USER:-}"
[ -n "$USER_NAME" ] && [ "$USER_NAME" != root ] || { echo "Usa 'sudo' desde tu usuario normal (no como root directo)."; exit 1; }

HOME_DIR="$(dscl . -read "/Users/$USER_NAME" NFSHomeDirectory | awk '{print $2}')"
UID_USER="$(id -u "$USER_NAME")"
DEST="$HOME_DIR/.local/share/saiwatch"
CONF="$HOME_DIR/.config/saiwatch/config.ini"
AGENT="$HOME_DIR/Library/LaunchAgents/com.saiwatch.plist"
DAEMON=/Library/LaunchDaemons/com.saiwatch.plist
LOG=/var/log/saiwatch.log
PY="$(sudo -u "$USER_NAME" -i command -v python3 2>/dev/null || command -v python3)"

[ -d "$DEST/saiwatch" ] || { echo "No está instalado en $DEST. Ejecuta antes ./deploy/install-macos.sh"; exit 1; }
[ -f "$CONF" ] || { echo "No existe $CONF"; exit 1; }

echo "== 1/3 Deteniendo el LaunchAgent (si existe) =="
# Si siguieran los dos activos con el mismo token, se pisarían en getUpdates.
launchctl bootout "gui/$UID_USER/com.saiwatch" 2>/dev/null || true
rm -f "$AGENT"

echo "== 2/3 Creando LaunchDaemon (se ejecuta como $USER_NAME) =="
touch "$LOG"; chown "$USER_NAME" "$LOG"; chmod 640 "$LOG"
cat > "$DAEMON" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>com.saiwatch</string>
    <key>UserName</key><string>$USER_NAME</string>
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
    <key>ThrottleInterval</key><integer>10</integer>
    <key>StandardOutPath</key><string>$LOG</string>
    <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF
chown root:wheel "$DAEMON"; chmod 644 "$DAEMON"
plutil -lint "$DAEMON" >/dev/null

echo "== 3/3 Arrancando =="
launchctl bootout system/com.saiwatch 2>/dev/null || true
launchctl bootstrap system "$DAEMON"
sleep 3
tail -n 8 "$LOG" || true

echo
echo "Listo. Ahora arranca con el equipo, sin iniciar sesión."
echo "Log:       $LOG"
echo "Reiniciar: sudo launchctl kickstart -k system/com.saiwatch"
echo "Quitar:    sudo launchctl bootout system/com.saiwatch && sudo rm $DAEMON"
echo "Nota: si el disco tiene FileVault, tras un reinicio el Mac espera a que se desbloquee el disco."
