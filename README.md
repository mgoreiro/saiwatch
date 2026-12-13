# saiwatch

Monitoriza un SAI (UPS) conectado por USB y avisa por un bot de Telegram. Funciona en Linux y macOS, con Python 3.9+ y **sin dependencias externas** (solo biblioteca estándar).

## Qué hace

**Avisos automáticos** (con su duración cuando procede):
- Corte de corriente y vuelta de la red (indica cuánto duró el corte).
- Batería por debajo de un umbral (`low_battery_percent`, 30 % por defecto).
- Batería crítica.
- Pérdida y recuperación de la comunicación con el SAI.
- **Resumen semanal** automático (lunes 09:00 por defecto) con cortes, tiempo sin red, disponibilidad, batería mínima y gráfica de 7 días.
- Opcional: **apagado automático** del equipo con batería crítica (ver más abajo).

**Comandos** (también en el botón **Menú** de Telegram, con botones inline):

| Comando | Descripción |
|---|---|
| `/estado` | Estado actual. Botones: 🔄 Actualizar (edita el mismo mensaje), 📈 Gráfica, 📜 Historial, 📊 Resumen |
| `/grafica [rango]` | Gráfica PNG de la batería. Rangos: `1h`, `6h`, `24h` (defecto), `7d`… hasta `retention_days` |
| `/historial [n]` | Últimos `n` eventos (10 por defecto, máx. 30) |
| `/resumen` | Cortes de los últimos `retention_days` días: nº, tiempo total sin red, el más largo y el último |
| `/semanal` | Resumen de los últimos 7 días con gráfica (el mismo que se envía solo cada semana) |
| `/apagado` | Estado del apagado automático (y cuenta atrás si la hay) |
| `/id` | Devuelve tu chat id (responde a cualquiera) |
| `/ayuda` | Lista de comandos |

La gráfica se genera sin librerías (PNG con `zlib`): línea azul = % de batería, franjas rojas = tramos funcionando con batería, huecos = sin datos.

## Requisitos

Python 3.9+ y una forma de leer el SAI. `backend = auto` usa el primero disponible en este orden:

| Backend | Plataforma | Requisito | Datos |
|---|---|---|---|
| `nut` | Linux y macOS (**recomendado**) | [NUT](https://networkupstools.org) configurado (`upsc`) | estado, carga %, autonomía, carga, tensión |
| `apcupsd` | Linux y macOS (APC) | `apcaccess` funcionando | ídem |
| `pmset` | solo macOS | el SAI aparece en `pmset -g batt` | estado y % de batería (autonomía solo en corte) |

Para NUT: `sudo apt install nut` (Linux) o `brew install nut` (macOS); define el SAI en `ups.conf` (driver típico `usbhid-ups`, modo `standalone`) y comprueba con `upsc -l` y `upsc <nombre>@localhost`.

## Puesta en marcha

1. En Telegram, habla con **@BotFather** → `/newbot` y copia el token.
2. `cp config.example.ini config.ini` y pon el `token`.
3. Arranca `python3 -m saiwatch`, escribe `/id` al bot y pon ese número en `allowed_chat_ids`. Reinicia.
4. Prueba la lectura sin Telegram: `python3 -m saiwatch --check`.

Un único proceso por token: dos instancias con el mismo bot se pisan (error 409 en `getUpdates`). Si monitorizas varios SAI en varias máquinas, usa un bot distinto en cada una.

## Instalación como servicio

Los instaladores son interactivos (piden token y chat id; el token no se muestra) y no tocan una configuración existente.

### macOS

```bash
./deploy/install-macos.sh                  # LaunchAgent (necesita sesión iniciada)
sudo ./deploy/install-macos-daemon.sh      # LaunchDaemon (arranca con el equipo, sin sesión)
```

- Comprueba el SAI, copia el programa a `~/.local/share/saiwatch`, guarda la configuración en `~/.config/saiwatch/config.ini` (permisos 600).
- El daemon se ejecuta como tu usuario (no root), reemplaza al LaunchAgent y escribe en `/var/log/saiwatch.log`.
- Con FileVault activo, tras un reinicio el servicio no arranca hasta desbloquear el disco.

### Linux (Debian/Ubuntu/Armbian, p. ej. Orange Pi)

```bash
sudo ./deploy/install-linux.sh
```

- Instala `nut` y `python3`, detecta el SAI con `nut-scanner` (si no, `usbhid-ups` genérico), configura NUT en modo `standalone` escuchando solo en `127.0.0.1`.
- Copia el programa a `/opt/saiwatch`, crea el usuario de sistema `saiwatch` y la configuración en `/etc/saiwatch.ini` (640, `root:saiwatch`).
- Crea el servicio systemd `saiwatch` (reinicio automático, `StateDirectory=saiwatch` para la base de datos en `/var/lib/saiwatch`).
- Si NUT no lee el SAI: reenchufa el cable USB, mira `journalctl -u nut-server -n 30`, o fuerza otro driver: `sudo NUT_DRIVER=nutdrv_qx ./deploy/install-linux.sh`.
- Sin preguntas: `sudo SAIWATCH_TOKEN=... SAIWATCH_CHAT_ID=... ./deploy/install-linux.sh`.

## Apagado automático (opcional)

Apaga el equipo donde corre saiwatch cuando el SAI se queda sin batería. **Está desactivado por defecto.**

Condiciones (siempre con el SAI **en batería**; con red eléctrica nunca actúa):
- el SAI marca batería crítica (`on_low_battery`), o
- la carga baja de `battery_percent` (10 % por defecto; `0` desactiva este criterio). Con el backend `pmset` solo existe este segundo criterio, porque macOS no informa de "batería crítica".

Al cumplirse empieza una **cuenta atrás** de `grace_seconds` (60 s) y se avisa por Telegram con un botón **❌ Cancelar apagado**. Se cancela sola si vuelve la red; si la cancelas a mano no se rearma hasta que vuelva la red. Si se pierde la comunicación con el SAI durante la cuenta atrás, se apaga igualmente al vencer el margen (con la batería ya crítica es lo prudente).

**Activarlo** (una vez, en la máquina que lo ejecuta):

```bash
sudo ./deploy/enable-shutdown.sh
```

El script concede al usuario del servicio permiso `sudo` sin contraseña **solo** para `shutdown -h now` (`/etc/sudoers.d/saiwatch`, validado con `visudo`), en Linux ajusta el servicio systemd (`NoNewPrivileges=false`, `ProtectSystem=full`) y activa `[shutdown]` en modo **simulación** (`dry_run = true`: avisa pero no apaga). Prueba el flujo desenchufando el SAI y, cuando todo sea correcto, pon `dry_run = false` y reinicia el servicio. Para revocar el permiso: `sudo rm /etc/sudoers.d/saiwatch`.

Notas: apaga el equipo que ejecuta saiwatch, no otros; el equipo no se reenciende solo al volver la luz salvo que su firmware lo permita (macOS: Ajustes → Energía → "Arrancar automáticamente tras un fallo de alimentación").

## Operación

| | macOS (daemon) | Linux |
|---|---|---|
| Log | `tail -f /var/log/saiwatch.log` | `journalctl -u saiwatch -f` |
| Reiniciar | `sudo launchctl kickstart -k system/com.saiwatch` | `sudo systemctl restart saiwatch` |
| Estado | `sudo launchctl print system/com.saiwatch` | `systemctl status saiwatch` |
| Quitar | `sudo launchctl bootout system/com.saiwatch && sudo rm /Library/LaunchDaemons/com.saiwatch.plist` | `sudo systemctl disable --now saiwatch` |

### Actualizar una instalación existente

- Linux: `sudo ./deploy/install-linux.sh` (idempotente; no toca NUT ni la configuración, regenera el servicio).
- macOS (daemon), desde la carpeta que contiene `saiwatch/`:
  ```bash
  sudo cp -R saiwatch/. ~/.local/share/saiwatch/saiwatch/ && sudo launchctl kickstart -k system/com.saiwatch
  ```
- Comprobación: `/start` debe mostrar la ayuda con `/grafica`, `/historial` y `/resumen`.

## Configuración

Búsqueda de `config.ini`: `-c <ruta>`, `./config.ini`, `~/.config/saiwatch/config.ini`, `/etc/saiwatch.ini`. Variables de entorno: `SAIWATCH_TOKEN`, `SAIWATCH_CHAT_IDS` (sustituyen al fichero).

| Sección | Clave | Defecto | Descripción |
|---|---|---|---|
| `telegram` | `token` | — | Token de @BotFather |
| | `allowed_chat_ids` | — | Chats autorizados, separados por comas (los de grupo son negativos) |
| `ups` | `backend` | `auto` | `auto`, `nut`, `apcupsd` o `pmset` |
| | `name` | vacío | Solo NUT, `ups@host`. Vacío = primero de `upsc -l` |
| | `poll_interval` | `10` | Segundos entre lecturas (mín. 2) |
| | `low_battery_percent` | `30` | Umbral del aviso de batería baja |
| | `fail_threshold` | `3` | Lecturas fallidas seguidas antes de avisar de pérdida de comunicación |
| `history` | `db_path` | vacío | Vacío = `~/.local/share/saiwatch/saiwatch.db` (o `$STATE_DIRECTORY` bajo systemd) |
| | `retention_days` | `30` | Días de histórico; límite del rango de `/grafica` y `/resumen` |
| | `sample_interval` | `60` | Segundos entre muestras de la gráfica (mín. 10) |
| `report` | `weekly` | `true` | Resumen semanal automático |
| | `weekday` | `lunes` | `lunes`..`domingo`, `mon`..`sun` o `0`-`6` |
| | `hour` | `9` | Hora local (0-23) |
| `shutdown` | `enabled` | `false` | Activa el apagado automático |
| | `battery_percent` | `10` | Apagar con la carga ≤ este % en batería (0 = no usar) |
| | `on_low_battery` | `true` | Apagar también si el SAI marca batería crítica |
| | `grace_seconds` | `60` | Cuenta atrás cancelable (mín. 10) |
| | `dry_run` | `false` | Solo simular: avisar sin apagar |

## Seguridad

- Solo los chats de `allowed_chat_ids` reciben avisos o pueden consultar; al resto se les ignora (solo `/id` responde, y `/start` indica cómo autorizarse).
- El token se guarda en un fichero con permisos restringidos y nunca se escribe en los logs.
- NUT, en la instalación Linux, escucha solo en `127.0.0.1`. Para leer un SAI remoto (`name = ups@IP`) habría que abrir `upsd` en la red: restringe el acceso por firewall.

## Arquitectura

```
saiwatch/
  __main__.py   arranque, bucle del monitor (hilo), bucle de Telegram, comandos y botones
  ups.py        backends NUT / apcupsd / pmset → Reading normalizado
  shutdown.py   apagado automático: política, cuenta atrás y ejecución
  monitor.py    formato de mensajes y detección de eventos (corte, red_ok, batería…)
  store.py      SQLite: tablas samples (gráfica) y events (histórico)
  charts.py     gráfica PNG sin dependencias (zlib + fuente 3x5 propia)
  telegram.py   cliente de la Bot API (urllib): mensajes, edición, fotos, callbacks
  config.py     lectura de config.ini / variables de entorno
deploy/         instaladores y plantillas (macOS agent y daemon, Linux systemd)
tests/          tests unitarios (unittest)
```

Flujo: un hilo lee el SAI cada `poll_interval`, compara con la lectura anterior (`detect_events`), guarda eventos y muestras en SQLite y avisa por Telegram. El hilo principal hace *long polling* de `getUpdates` y atiende comandos y botones. Un fallo de la base de datos se registra pero no detiene el monitor.

El resumen semanal se envía la primera vez que el servicio está activo pasada la hora programada de cada semana; el último envío se guarda en la tabla `meta` para no repetirlo tras un reinicio (y, si se instala a mitad de semana, el primero llega en la siguiente fecha programada).

Eventos registrados: `inicio`, `corte`, `red_ok` (con duración), `bateria_baja`, `bateria_critica`, `sin_comunicacion`, `comunicacion_ok`, `apagado_programado`, `apagado_cancelado`, `apagado`.

## Solución de problemas

| Síntoma | Causa probable |
|---|---|
| `--check` dice "no reconoce ningún SAI" | macOS no lo lista en `pmset -g batt`: instala NUT. En Linux, `upsc -l` vacío: revisa `ups.conf` y el cable |
| El bot no responde | Token mal pegado (log con `401`), o dos instancias con el mismo token (`409`) |
| Responde pero no avisa | Tu chat id no está en `allowed_chat_ids` |
| Ayuda antigua tras actualizar | El servicio sigue con el código viejo: copia los ficheros y reinicia |
| `/grafica` dice que no hay datos | Espera unos minutos (una muestra cada `sample_interval` s) |
| "No se pudo apagar el equipo" | Falta el permiso sudo: ejecuta `sudo ./deploy/enable-shutdown.sh` |
| El servicio no arranca tras un reinicio (macOS) | LaunchAgent sin sesión iniciada, o FileVault sin desbloquear |

## Tests

```bash
python3 -m unittest discover tests
```

## Autor y licencia

Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>

Este programa es software libre: puedes redistribuirlo y/o modificarlo bajo los términos de la
Licencia Pública General de GNU publicada por la Free Software Foundation, ya sea la versión 3
de la licencia o (a tu elección) cualquier versión posterior. Se distribuye SIN NINGUNA GARANTÍA.
Consulta el fichero [LICENSE](LICENSE).
