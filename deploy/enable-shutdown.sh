#!/usr/bin/env bash
# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
# Permite que saiwatch apague el equipo (sin ser root) y activa [shutdown] en su configuración.
# Concede a UN usuario el permiso sudo sin contraseña para UN solo comando: shutdown -h now.
# Uso:  sudo ./deploy/enable-shutdown.sh
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "Ejecuta con sudo: sudo $0"; exit 1; }

OS="$(uname -s)"
if [ "$OS" = Darwin ]; then
  SVC_USER="${SUDO_USER:-}"
  [ -n "$SVC_USER" ] && [ "$SVC_USER" != root ] || { echo "Usa sudo desde tu usuario normal."; exit 1; }
  HOME_DIR="$(dscl . -read "/Users/$SVC_USER" NFSHomeDirectory | awk '{print $2}')"
  CONF="$HOME_DIR/.config/saiwatch/config.ini"
  SHUTDOWN_BIN=/sbin/shutdown
else
  SVC_USER=saiwatch
  id "$SVC_USER" >/dev/null 2>&1 || { echo "No existe el usuario saiwatch: instala antes con install-linux.sh"; exit 1; }
  CONF=/etc/saiwatch.ini
  SHUTDOWN_BIN="$(PATH=/sbin:/usr/sbin:/usr/bin:/bin command -v shutdown || true)"
fi
[ -x "$SHUTDOWN_BIN" ] || { echo "No se encuentra shutdown ($SHUTDOWN_BIN)"; exit 1; }
[ -f "$CONF" ] || { echo "No existe $CONF"; exit 1; }

echo "Usuario del servicio : $SVC_USER"
echo "Comando permitido    : $SHUTDOWN_BIN -h now (sin contraseña)"
echo "Configuración        : $CONF"
read -r -p "¿Continuar? [s/N] " a </dev/tty
[[ "$a" =~ ^[sSyY]$ ]] || exit 1

echo "== 1/3 Permiso sudo (solo ese comando) =="
TMP="$(mktemp)"
echo "$SVC_USER ALL=(root) NOPASSWD: $SHUTDOWN_BIN -h now" > "$TMP"
visudo -cf "$TMP" >/dev/null || { echo "sudoers inválido, abortando"; rm -f "$TMP"; exit 1; }
install -m 0440 -o root -g "$( [ "$OS" = Darwin ] && echo wheel || echo root )" "$TMP" /etc/sudoers.d/saiwatch
rm -f "$TMP"

if [ "$OS" != Darwin ]; then
  echo "== Ajuste del servicio systemd (sudo no funciona con NoNewPrivileges) =="
  mkdir -p /etc/systemd/system/saiwatch.service.d
  cat > /etc/systemd/system/saiwatch.service.d/shutdown.conf <<'EOT'
[Service]
NoNewPrivileges=false
ProtectSystem=full
EOT
  systemctl daemon-reload
fi

echo "== 2/3 Activando [shutdown] en la configuración (en modo simulación) =="
if grep -q '^\[shutdown\]' "$CONF"; then
  sed -i.bak 's/^enabled *=.*/enabled = true/; s/^dry_run *=.*/dry_run = true/' "$CONF" && rm -f "$CONF.bak"
else
  cat >> "$CONF" <<'EOT'

[shutdown]
enabled = true
battery_percent = 10
on_low_battery = true
grace_seconds = 60
dry_run = true
EOT
fi

echo "== 3/3 Reiniciando saiwatch =="
if [ "$OS" = Darwin ]; then
  launchctl kickstart -k system/com.saiwatch 2>/dev/null || echo "Reinicia manualmente: sudo launchctl kickstart -k system/com.saiwatch"
else
  systemctl restart saiwatch
fi

cat <<EOT

Listo, en MODO SIMULACIÓN (dry_run = true): avisa pero NO apaga.
1. Comprueba con /apagado en el bot.
2. Prueba de verdad el permiso:  sudo -u $SVC_USER sudo -n -l $SHUTDOWN_BIN -h now   (debe listar el comando)
3. Para apagar de verdad, pon dry_run = false en $CONF y reinicia el servicio.
Para revocar:  sudo rm /etc/sudoers.d/saiwatch
EOT
