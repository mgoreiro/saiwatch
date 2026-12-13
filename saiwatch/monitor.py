# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Formato de mensajes y detección de eventos entre lecturas."""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import Optional

from .ups import Reading

LABELS = {
    "inicio": "🟢 saiwatch iniciado",
    "corte": "⚠️ Corte de corriente",
    "red_ok": "✅ Red restablecida",
    "bateria_baja": "🪫 Batería bajo el umbral",
    "bateria_critica": "🔴 Batería crítica",
    "sin_comunicacion": "❓ Sin comunicación con el SAI",
    "comunicacion_ok": "✅ Comunicación recuperada",
    "apagado_programado": "🛑 Apagado automático programado",
    "apagado_cancelado": "✋ Apagado automático cancelado",
    "apagado": "🛑 Equipo apagado por batería crítica",
}


@dataclass
class Event:
    kind: str
    text: str                       # mensaje completo para Telegram
    duration_s: Optional[int] = None


def fmt_runtime(seconds: Optional[int]) -> str:
    if seconds is None:
        return "?"
    m = seconds // 60
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"


def fmt_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "?"
    s = int(seconds)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s" if s < 600 else f"{s // 60} min"
    return f"{s // 3600} h {(s % 3600) // 60} min"


def fmt_ts(ts: float) -> str:
    return time.strftime("%d/%m %H:%M", time.localtime(ts))


def format_status(r: Reading) -> str:
    if r.low_battery:
        head = "🔴 BATERÍA CRÍTICA"
    elif r.on_battery:
        head = "🔋 Funcionando con batería (sin red eléctrica)"
    else:
        head = "🔌 Red eléctrica OK"
    lines = [head]
    if r.charge is not None:
        lines.append(f"Batería: {r.charge:.0f}%")
    if r.runtime_s is not None:
        lines.append(f"Autonomía: {fmt_runtime(r.runtime_s)}")
    if r.load is not None:
        lines.append(f"Carga: {r.load:.0f}%")
    if r.input_v is not None:
        lines.append(f"Tensión de entrada: {r.input_v:.0f} V")
    if r.model:
        lines.append(f"Modelo: {r.model}")
    lines.append(f"Estado: {r.raw_status} ({r.backend})")
    return "\n".join(lines)


def detect_events(
    prev: Optional[Reading], cur: Reading, low_percent: int, outage_s: Optional[float] = None
) -> list[Event]:
    """Eventos al pasar de `prev` a `cur`. `outage_s`: duración del corte si acaba de terminar."""
    if prev is None:
        return []
    out = []
    if cur.on_battery and not prev.on_battery:
        out.append(Event("corte", "⚠️ Corte de corriente: el SAI ha pasado a batería.\n" + format_status(cur)))
    elif prev.on_battery and not cur.on_battery:
        extra = f" tras {fmt_duration(outage_s)} sin red" if outage_s is not None else ""
        out.append(
            Event(
                "red_ok",
                f"✅ Suministro eléctrico restablecido{extra}.\n" + format_status(cur),
                int(outage_s) if outage_s is not None else None,
            )
        )
    if cur.low_battery and not prev.low_battery:
        out.append(Event("bateria_critica", "🔴 Batería del SAI casi agotada, el apagado es inminente.\n" + format_status(cur)))
    if (
        cur.on_battery
        and not cur.low_battery
        and cur.charge is not None
        and prev.charge is not None
        and prev.charge >= low_percent > cur.charge
    ):
        out.append(
            Event("bateria_baja", f"🪫 La batería ha bajado del {low_percent}% ({cur.charge:.0f}%).\n" + format_status(cur))
        )
    return out


def format_history(rows) -> str:
    """rows: [(ts, kind, charge, duration_s)] más recientes primero."""
    if not rows:
        return "📜 Aún no hay eventos registrados."
    lines = ["📜 Últimos eventos"]
    for ts, kind, charge, dur in rows:
        line = f"{fmt_ts(ts)}  {LABELS.get(kind, kind)}"
        if kind == "red_ok" and dur is not None:
            line += f" (corte de {fmt_duration(dur)})"
        elif charge is not None and kind in ("corte", "bateria_baja", "bateria_critica"):
            line += f" ({charge:.0f}%)"
        lines.append(line)
    return "\n".join(lines)


def format_summary(events, days: int, since_ts: Optional[int]) -> str:
    """events: eventos de los últimos `days` días [(ts, kind, charge, duration_s)] ordenados por tiempo."""
    cortes = [e for e in events if e[1] == "corte"]
    durs = [e[3] for e in events if e[1] == "red_ok" and e[3] is not None]
    lines = [f"📊 Resumen (últimos {days} días)"]
    if since_ts:
        lines.append(f"Datos desde: {fmt_ts(since_ts)}")
    if not cortes:
        lines.append("Cortes de corriente: 0 🎉")
        return "\n".join(lines)
    lines.append(f"Cortes de corriente: {len(cortes)}")
    if durs:
        lines.append(f"Tiempo total sin red: {fmt_duration(sum(durs))}")
        lines.append(f"Corte más largo: {fmt_duration(max(durs))}")
    lines.append(f"Último corte: {fmt_ts(cortes[-1][0])}")
    return "\n".join(lines)


def last_scheduled(now: float, weekday: int, hour: int) -> float:
    """Última ocurrencia (hora local) de `weekday` a las `hour`:00 que no sea posterior a `now`."""
    dt = datetime.fromtimestamp(now)
    cand = dt.replace(hour=hour, minute=0, second=0, microsecond=0) - timedelta(days=(dt.weekday() - weekday) % 7)
    if cand > dt:
        cand -= timedelta(days=7)
    return cand.timestamp()


def format_weekly(events, samples, now: float, days: int = 7) -> str:
    """events: [(ts, kind, charge, duration_s)]; samples: [(ts, charge, on_battery)] de los últimos `days` días."""
    start = now - days * 86400
    fmt = lambda t: time.strftime("%d/%m", time.localtime(t))  # noqa: E731
    lines = [f"📅 Resumen semanal ({fmt(start)} – {fmt(now)})"]

    cortes = [e for e in events if e[1] == "corte"]
    durs = [e[3] for e in events if e[1] == "red_ok" and e[3] is not None]
    if not cortes:
        lines.append("Cortes de corriente: 0 🎉")
    else:
        lines.append(f"Cortes de corriente: {len(cortes)}")
        if durs:
            lines.append(f"Tiempo total sin red: {fmt_duration(sum(durs))}")
            lines.append(f"Corte más largo: {fmt_duration(max(durs))}")

    if len(samples) >= 10:
        ob = sum(1 for s in samples if s[2])
        lines.append(f"Red eléctrica disponible: {100 * (1 - ob / len(samples)):.2f} %")
    charges = [s[1] for s in samples if s[1] is not None]
    if charges:
        lines.append(f"Batería mínima: {min(charges):.0f}%")

    low = sum(1 for e in events if e[1] == "bateria_baja")
    crit = sum(1 for e in events if e[1] == "bateria_critica")
    shut = sum(1 for e in events if e[1] == "apagado")
    if low:
        lines.append(f"Avisos de batería baja: {low}")
    if crit:
        lines.append(f"Batería crítica: {crit}")
    if shut:
        lines.append(f"Apagados automáticos: {shut}")
    if not samples:
        lines.append("(Aún no hay muestras suficientes de la semana.)")
    return "\n".join(lines)
