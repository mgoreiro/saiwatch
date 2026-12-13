#!/usr/bin/env bash
# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
# Instala NUT + saiwatch como servicio systemd en Debian/Ubuntu/Armbian (p. ej. Orange Pi).
# Uso:  sudo ./deploy/install-linux.sh
# Variables opcionales: SAIWATCH_TOKEN, SAIWATCH_CHAT_ID, NUT_DRIVER (fuerza el driver NUT)
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "Ejecuta con sudo: sudo $0"; exit 1; }
command -v apt-get >/dev/null || { echo "Este instalador requiere apt (Debian/Ubuntu/Armbian)."; exit 1; }
command -v systemctl >/dev/null || { echo "Se necesita systemd."; exit 1; }

SRC="$(cd "$(dirname "$0")/.." && pwd)"
DEST=/opt/saiwatch
CONF=/etc/saiwatch.ini
UNIT=/etc/systemd/system/saiwatch.service

echo "== 1/5 Instalando paquetes (nut, python3) =="
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y nut python3

echo "== 2/5 Configurando NUT para el SAI USB =="
EXISTING="$(upsc -l localhost 2>/dev/null | head -1 || true)"
if [ -n "$EXISTING" ]; then
  echo "NUT ya tiene un SAI configurado: $EXISTING. No se toca."
else
  DRIVER="${NUT_DRIVER:-}"; PORT=auto; VID=""; PID=""
  SCAN="$(nut-scanner -U -q 2>/dev/null || true)"
  if [ -n "$SCAN" ]; then
    get() { echo "$SCAN" | awk -F'"' -v k="$1" '$1 ~ "^[[:space:]]*"k"[[:space:]]*=" {print $2; exit}'; }
    [ -n "$DRIVER" ] || DRIVER="$(get driver)"
    VID="$(get vendorid)"; PID="$(get productid)"
    echo "Detectado por nut-scanner: driver=${DRIVER:-?} vendorid=${VID:-?} productid=${PID:-?}"
  else
    echo "nut-scanner no detectó ningún SAI USB (¿está conectado?). Se usará usbhid-ups genérico."
  fi
  DRIVER="${DRIVER:-usbhid-ups}"
  [ -f /etc/nut/ups.conf ] && cp -n /etc/nut/ups.conf /etc/nut/ups.conf.orig
  {
    echo "maxretry = 3"
    echo
    echo "[ups]"
    echo "    driver = $DRIVER"
    echo "    port = $PORT"
    [ -z "$VID" ] || echo "    vendorid = $VID"
    [ -z "$PID" ] || echo "    productid = $PID"
    echo "    desc = \"SAI USB\""
  } > /etc/nut/ups.conf
  # Solo escucha en local: saiwatch lee desde la propia máquina.
  sed -i 's/^MODE=.*/MODE=standalone/' /etc/nut/nut.conf
  grep -q '^LISTEN' /etc/nut/upsd.conf 2>/dev/null || echo "LISTEN 127.0.0.1 3493" >> /etc/nut/upsd.conf
  chown root:nut /etc/nut/ups.conf; chmod 640 /etc/nut/ups.conf

  udevadm control --reload-rules 2>/dev/null || true
  udevadm trigger 2>/dev/null || true
  systemctl enable nut-server >/dev/null 2>&1 || true
  systemctl restart nut-driver-enumerator 2>/dev/null || true
  systemctl restart nut-driver.target 2>/dev/null || systemctl restart nut-driver 2>/dev/null || true
  systemctl restart nut-server
  sleep 6
fi

FIRST="$(upsc -l localhost 2>/dev/null | head -1 || true)"
if [ -z "$FIRST" ] || ! upsc "${FIRST}@localhost" >/dev/null 2>&1; then
  echo
  echo "AVISO: NUT aún no lee el SAI. Prueba a desenchufar y volver a enchufar el cable USB,"
  echo "y revisa: journalctl -u nut-driver@ups -u nut-server -n 30"
  echo "Si el driver no es el adecuado, vuelve a ejecutar con p. ej.:  sudo NUT_DRIVER=nutdrv_qx $0"
  read -r -p "¿Continuar instalando saiwatch igualmente? [s/N] " a </dev/tty
  [[ "$a" =~ ^[sSyY]$ ]] || exit 1
else
  upsc "${FIRST}@localhost" 2>/dev/null | grep -E '^(ups.status|battery.charge|ups.model|device.model)' || true
fi

echo "== 3/5 Copiando saiwatch a $DEST =="
id saiwatch >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin saiwatch
mkdir -p "$DEST"
rm -rf "$DEST/saiwatch"
cp -R "$SRC/saiwatch" "$DEST/saiwatch"
find "$DEST" -name __pycache__ -prune -exec rm -rf {} +
chown -R root:root "$DEST"

echo "== 4/5 Configuración =="
if [ -f "$CONF" ]; then
  echo "Ya existe $CONF; no se modifica."
else
  TOKEN="${SAIWATCH_TOKEN:-}"; CHAT="${SAIWATCH_CHAT_ID:-}"
  if [ -z "$TOKEN" ]; then
    read -r -s -p "Token del bot (de @BotFather; no se muestra): " TOKEN </dev/tty; echo
  fi
  if [ -z "$CHAT" ] && [ -z "${SAIWATCH_TOKEN:-}" ]; then
    read -r -p "Tu chat id (vacío = lo obtienes luego con /id): " CHAT </dev/tty
  fi
  umask 077
  cp "$SRC/config.example.ini" "$CONF"
  sed -i "s|^token =.*|token = $TOKEN|; s|^allowed_chat_ids =.*|allowed_chat_ids = $CHAT|; s|^backend =.*|backend = nut|; s|^name =.*|name = ups@localhost|" "$CONF"
  chown root:saiwatch "$CONF"; chmod 640 "$CONF"
fi
# Si el SAI no se llama "ups", usa el que liste NUT
[ -z "$FIRST" ] || sed -i "s|^name = ups@localhost|name = ${FIRST}@localhost|" "$CONF"

echo "== 5/5 Instalando servicio systemd =="
cat > "$UNIT" <<EOF
[Unit]
Description=saiwatch - monitor de SAI por Telegram
After=network-online.target nut-server.service
Wants=network-online.target

[Service]
User=saiwatch
Group=saiwatch
WorkingDirectory=$DEST
ExecStart=$(command -v python3) -m saiwatch -c $CONF
Restart=always
RestartSec=10
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
StateDirectory=saiwatch

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable saiwatch >/dev/null
systemctl restart saiwatch
sleep 2
systemctl --no-pager --lines=8 status saiwatch || true

echo
echo "Listo. Logs: journalctl -u saiwatch -f"
echo "Si no pusiste chat id: escribe /id a tu bot, añádelo en $CONF y: sudo systemctl restart saiwatch"
