# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import argparse
import logging
import re
import signal
import threading
import time
from types import SimpleNamespace

from . import charts
from .config import load_config
from .monitor import (
    LABELS,
    detect_events,
    format_history,
    format_status,
    format_summary,
    format_weekly,
    last_scheduled,
)
from .shutdown import Guard, run_shutdown
from .store import Store
from .telegram import Telegram, TelegramError
from .ups import UpsError, make_backend

log = logging.getLogger("saiwatch")

COMMANDS = [
    ("estado", "Estado actual del SAI"),
    ("grafica", "Gráfica de batería (ej. /grafica 7d)"),
    ("historial", "Últimos eventos"),
    ("resumen", "Resumen de cortes"),
    ("semanal", "Resumen de los últimos 7 días"),
    ("apagado", "Estado del apagado automático"),
    ("id", "Tu chat id"),
    ("ayuda", "Ayuda"),
]

HELP = (
    "Comandos:\n"
    "/estado - estado actual del SAI\n"
    "/grafica [1h|6h|24h|7d] - gráfica de la batería\n"
    "/historial [n] - últimos n eventos\n"
    "/resumen - resumen de cortes\n"
    "/semanal - resumen de los últimos 7 días\n"
    "/apagado - estado del apagado automático\n"
    "/id - tu chat id\n\n"
    "Recibirás avisos automáticos de corte de corriente, vuelta de la red, "
    "batería baja y pérdida de comunicación con el SAI."
)

STATUS_MARKUP = {
    "inline_keyboard": [
        [
            {"text": "🔄 Actualizar", "callback_data": "status"},
            {"text": "📈 Gráfica", "callback_data": "chart:24h"},
        ],
        [
            {"text": "📜 Historial", "callback_data": "hist"},
            {"text": "📊 Resumen", "callback_data": "sum"},
        ],
    ]
}
CANCEL_MARKUP = {"inline_keyboard": [[{"text": "❌ Cancelar apagado", "callback_data": "shut_cancel"}]]}
CHART_MARKUP = {
    "inline_keyboard": [
        [
            {"text": "1 h", "callback_data": "chart:1h"},
            {"text": "24 h", "callback_data": "chart:24h"},
            {"text": "7 d", "callback_data": "chart:7d"},
            {"text": "🏠 Menú", "callback_data": "status"},
        ]
    ]
}


# ------------------------------------------------------------------ envío
def notify(ctx, text: str, markup=None):
    for cid in ctx.cfg.chat_ids:
        try:
            ctx.bot.send(cid, text, markup)
        except TelegramError as e:
            log.warning("No se pudo enviar a %s: %s", cid, e)


def emit(ctx, kind: str, text: str, charge=None, duration_s=None, markup=None):
    """Registra un evento en el histórico y lo avisa por Telegram."""
    ctx.store.add_event(int(time.time()), kind, charge, duration_s)
    notify(ctx, text, markup)


def deliver_weekly(ctx, chat_ids, now: float, markup=None):
    start = int(now) - 7 * 86400
    text = format_weekly(ctx.store.events_since(start), ctx.store.samples_since(start), now)
    samples = ctx.store.samples_since(start)
    png = None
    if len(samples) >= 2:
        png = charts.render(samples, start, int(now), gap=max(300, ctx.cfg.sample_interval * 5))
    for cid in chat_ids:
        try:
            if png:
                ctx.bot.send_photo(cid, png, text, markup)
            else:
                ctx.bot.send(cid, text, markup)
        except TelegramError as e:
            log.warning("No se pudo enviar el resumen semanal a %s: %s", cid, e)


def handle_guard(ctx, act, cur):
    cfg = ctx.cfg
    sim = "🧪 SIMULACIÓN: " if cfg.shutdown_dry_run else ""
    charge = cur.charge if cur else None
    if act == "armed":
        emit(
            ctx, "apagado_programado",
            f"{sim}🛑 Batería crítica ({charge:.0f}%). El equipo se apagará en {cfg.shutdown_grace} s "
            "si no vuelve la red eléctrica." if charge is not None else
            f"{sim}🛑 Batería crítica. El equipo se apagará en {cfg.shutdown_grace} s si no vuelve la red eléctrica.",
            charge, markup=CANCEL_MARKUP,
        )
    elif act == "cancelled":
        emit(ctx, "apagado_cancelado", "✅ Ha vuelto la red eléctrica: apagado automático cancelado.", charge)
    elif act == "execute":
        emit(ctx, "apagado", f"{sim}🛑 Apagando el equipo ahora.", charge)
        err = run_shutdown(cfg.shutdown_dry_run)
        if err:
            log.error("Falló el apagado: %s", err)
            notify(ctx, f"❌ No se pudo apagar el equipo: {err}\n(¿has ejecutado deploy/enable-shutdown.sh?)")


# ---------------------------------------------------------------- monitor
def monitor_loop(ctx):
    cfg, store = ctx.cfg, ctx.store
    prev = None
    fails = 0
    comms_lost = False
    outage_start = None
    guard = ctx.guard
    last_report = float(store.get_meta("last_weekly") or time.time())
    last_sample = 0.0
    last_prune = 0.0

    while not ctx.stop.is_set():
        now = time.time()
        try:
            cur = ctx.backend.read()
            fails = 0

            if prev is None and cur.on_battery:  # reinicio durante un corte
                outage_start = store.last_event_ts("corte") or now
            if comms_lost:
                comms_lost = False
                emit(ctx, "comunicacion_ok", "✅ Recuperada la comunicación con el SAI.\n" + format_status(cur), cur.charge)
                prev = cur

            outage_s = None
            if prev is not None and prev.on_battery and not cur.on_battery and outage_start:
                outage_s = now - outage_start
            for ev in detect_events(prev, cur, cfg.low_percent, outage_s):
                log.info("Evento: %s", ev.kind)
                emit(ctx, ev.kind, ev.text, cur.charge, ev.duration_s)
                if ev.kind == "corte":
                    outage_start = now
                elif ev.kind == "red_ok":
                    outage_start = None
            prev = cur
            handle_guard(ctx, guard.step(now, cur), cur)

            if cfg.report_enabled and last_scheduled(now, cfg.report_weekday, cfg.report_hour) > last_report:
                last_report = now
                store.set_meta("last_weekly", str(now))
                log.info("Enviando resumen semanal")
                deliver_weekly(ctx, cfg.chat_ids, now)

            if now - last_sample >= cfg.sample_interval:
                last_sample = now
                store.add_sample(int(now), cur.charge, cur.on_battery)
            if now - last_prune >= 86400:
                last_prune = now
                store.prune(int(now) - cfg.retention_days * 86400)
        except UpsError as e:
            fails += 1
            log.warning("Error leyendo el SAI (%d): %s", fails, e)
            if fails >= cfg.fail_threshold and not comms_lost:
                comms_lost = True
                emit(ctx, "sin_comunicacion", f"❓ Sin comunicación con el SAI: {e}")
            handle_guard(ctx, guard.step(now, None), prev)
        ctx.stop.wait(cfg.poll_interval)


# --------------------------------------------------------------- acciones
def parse_range(arg: str, max_days: int) -> tuple[int, str]:
    m = re.fullmatch(r"(\d+)\s*([hd])", arg.strip().lower())
    if not m or int(m.group(1)) < 1:
        return 24 * 3600, "24 h"
    n, unit = int(m.group(1)), m.group(2)
    secs = n * (3600 if unit == "h" else 86400)
    if secs > max_days * 86400:
        return max_days * 86400, f"{max_days} d"
    return secs, f"{n} {unit}"


def action_status(ctx, chat, msg_id):
    try:
        text = format_status(ctx.backend.read())
    except UpsError as e:
        text = f"❓ No se pudo leer el SAI: {e}"
    if msg_id:
        try:
            ctx.bot.edit(chat, msg_id, text, STATUS_MARKUP)
        except TelegramError as e:
            if "not modified" not in str(e):
                raise
    else:
        ctx.bot.send(chat, text, STATUS_MARKUP)


def action_chart(ctx, chat, arg):
    secs, label = parse_range(arg, ctx.cfg.retention_days)
    t1 = int(time.time())
    t0 = t1 - secs
    samples = ctx.store.samples_since(t0)
    if len(samples) < 2:
        ctx.bot.send(
            chat,
            f"📈 Aún no hay datos suficientes (se guarda una muestra cada {ctx.cfg.sample_interval} s).",
            STATUS_MARKUP,
        )
        return
    gap = max(300, ctx.cfg.sample_interval * 5)
    png = charts.render(samples, t0, t1, gap=gap)
    vals = [s[1] for s in samples if s[1] is not None]
    cap = f"📈 Batería, últimas {label}"
    if vals:
        cap += f" · mín {min(vals):.0f}% · máx {max(vals):.0f}%"
    cap += "\nFranjas rojas: funcionando con batería."
    ctx.bot.send_photo(chat, png, cap, CHART_MARKUP)


def action_history(ctx, chat, arg):
    n = int(arg) if arg.strip().isdigit() else 10
    ctx.bot.send(chat, format_history(ctx.store.events_last(max(1, min(n, 30)))), STATUS_MARKUP)


def action_summary(ctx, chat):
    days = ctx.cfg.retention_days
    events = ctx.store.events_since(int(time.time()) - days * 86400)
    ctx.bot.send(chat, format_summary(events, days, ctx.store.first_ts()), STATUS_MARKUP)


def action_week(ctx, chat):
    deliver_weekly(ctx, [chat], time.time(), STATUS_MARKUP)


def action_shutdown(ctx, chat):
    ctx.bot.send(chat, ctx.guard.describe(time.time()), STATUS_MARKUP)


def action_shutdown_cancel(ctx, chat):
    if ctx.guard.cancel():
        emit(ctx, "apagado_cancelado", "✋ Apagado automático cancelado a mano. No se reintentará hasta que vuelva la red.")
    else:
        ctx.bot.send(chat, "No hay ninguna cuenta atrás de apagado en marcha.")


def run_action(ctx, chat, data: str, msg_id=None):
    name, _, arg = data.partition(":")
    if name == "status":
        action_status(ctx, chat, msg_id)
    elif name == "chart":
        action_chart(ctx, chat, arg or "24h")
    elif name == "hist":
        action_history(ctx, chat, arg)
    elif name == "sum":
        action_summary(ctx, chat)
    elif name == "week":
        action_week(ctx, chat)
    elif name == "shut":
        action_shutdown(ctx, chat)
    elif name == "shut_cancel":
        action_shutdown_cancel(ctx, chat)


COMMAND_ACTIONS = {
    "/estado": "status", "/status": "status", "/menu": "status",
    "/grafica": "chart", "/historial": "hist", "/resumen": "sum", "/apagado": "shut", "/semanal": "week",
}


def handle_update(upd, ctx):
    cb = upd.get("callback_query")
    if cb:
        m = cb.get("message") or {}
        chat = (m.get("chat") or {}).get("id")
        ctx.bot.answer_callback(cb["id"])
        if chat in ctx.cfg.chat_ids:
            run_action(ctx, chat, cb.get("data", ""), m.get("message_id"))
        return

    msg = upd.get("message") or {}
    text = (msg.get("text") or "").strip()
    chat = (msg.get("chat") or {}).get("id")
    if chat is None or not text.startswith("/"):
        return
    parts = text.split(maxsplit=1)
    cmd = parts[0].split("@")[0].lower()
    arg = parts[1] if len(parts) > 1 else ""

    if cmd == "/id":
        ctx.bot.send(chat, f"Tu chat id es: {chat}")
        return
    if chat not in ctx.cfg.chat_ids:
        if cmd == "/start":
            ctx.bot.send(chat, f"No autorizado. Añade {chat} a allowed_chat_ids en la configuración.")
        return  # a desconocidos no se les responde

    if cmd in ("/start", "/ayuda", "/help"):
        ctx.bot.send(chat, HELP, STATUS_MARKUP)
    elif cmd in COMMAND_ACTIONS:
        run_action(ctx, chat, f"{COMMAND_ACTIONS[cmd]}:{arg}")
    else:
        ctx.bot.send(chat, "Comando no reconocido. /ayuda")


def poll_loop(ctx):
    offset = 0
    backoff = 1
    while not ctx.stop.is_set():
        try:
            for upd in ctx.bot.updates(offset):
                offset = upd["update_id"] + 1
                try:
                    handle_update(upd, ctx)
                except TelegramError as e:
                    log.warning("Error respondiendo: %s", e)
                except Exception:
                    log.exception("Error procesando una actualización")
            backoff = 1
        except TelegramError as e:
            log.warning("Error en getUpdates: %s (reintento en %ss)", e, backoff)
            ctx.stop.wait(backoff)
            backoff = min(backoff * 2, 60)


def setup_menu(bot: Telegram):
    try:
        bot.call(
            "setMyCommands",
            {"commands": [{"command": c, "description": d} for c, d in COMMANDS]},
            timeout=15,
        )
        bot.call("setChatMenuButton", {"menu_button": {"type": "commands"}}, timeout=15)
    except TelegramError as e:
        log.warning("No se pudo configurar el menú: %s", e)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="saiwatch", description="Monitor de SAI USB por Telegram")
    ap.add_argument("-c", "--config", help="ruta al config.ini")
    ap.add_argument("--check", action="store_true", help="leer el SAI una vez, mostrarlo y salir")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    cfg = load_config(args.config)
    try:
        backend = make_backend(cfg.backend, cfg.ups_name)
        if args.check:
            print(format_status(backend.read()))
            return 0
    except UpsError as e:
        raise SystemExit(f"Error: {e}")

    if not cfg.token:
        raise SystemExit("Falta el token del bot (config.ini [telegram] token o SAIWATCH_TOKEN).")
    if not cfg.chat_ids:
        log.warning("allowed_chat_ids vacío: nadie recibirá avisos. Escribe /id al bot para obtener tu id.")

    try:
        store = Store(cfg.db_path)
    except Exception as e:
        raise SystemExit(f"No se puede abrir la base de datos {cfg.db_path}: {e}")

    ctx = SimpleNamespace(cfg=cfg, backend=backend, bot=Telegram(cfg.token), store=store, stop=threading.Event(), guard=Guard(cfg))
    signal.signal(signal.SIGINT, lambda *_: ctx.stop.set())
    signal.signal(signal.SIGTERM, lambda *_: ctx.stop.set())

    setup_menu(ctx.bot)
    try:
        first = format_status(backend.read())
    except UpsError as e:
        first = f"❓ Aún no se puede leer el SAI: {e}"
    emit(ctx, "inicio", f"{LABELS['inicio']}.\n" + first)

    threading.Thread(target=monitor_loop, args=(ctx,), daemon=True).start()
    if cfg.shutdown_enabled:
        log.warning("Apagado automático ACTIVADO%s", " (simulación)" if cfg.shutdown_dry_run else "")
    log.info("En marcha (backend=%s, cada %ss, histórico en %s)", cfg.backend, cfg.poll_interval, cfg.db_path)
    poll_loop(ctx)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
