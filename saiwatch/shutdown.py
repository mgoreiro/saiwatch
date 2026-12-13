# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Apagado automático del equipo cuando el SAI está en batería crítica.

Es opt-in (`[shutdown] enabled = true`). Nunca actúa si hay red eléctrica.
Al cumplirse la condición arranca una cuenta atrás (`grace_seconds`) que se
cancela sola si vuelve la red, o a mano desde el botón de Telegram.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from typing import Optional

from .ups import Reading


def should_trigger(cfg, r: Reading) -> bool:
    if not cfg.shutdown_enabled or not r.on_battery:
        return False
    if cfg.shutdown_on_low_battery and r.low_battery:
        return True
    return cfg.shutdown_percent > 0 and r.charge is not None and r.charge <= cfg.shutdown_percent


def shutdown_path() -> str:
    return shutil.which("shutdown", path=os.pathsep.join(["/sbin", "/usr/sbin", "/usr/bin", "/bin"])) or "/sbin/shutdown"


def build_command() -> list[str]:
    """Comando de apagado; sin ser root usa `sudo -n` (ver deploy/enable-shutdown.sh)."""
    prefix = [] if os.geteuid() == 0 else ["sudo", "-n"]
    return prefix + [shutdown_path(), "-h", "now"]


def run_shutdown(dry_run: bool) -> Optional[str]:
    """Ejecuta el apagado. Devuelve None si fue bien o el texto del error."""
    if dry_run:
        return None
    try:
        p = subprocess.run(build_command(), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return str(e)
    if p.returncode != 0:
        return (p.stderr or p.stdout).strip() or f"código {p.returncode}"
    return None


class Guard:
    """Máquina de estados de la cuenta atrás. `step` devuelve None, 'armed', 'cancelled' o 'execute'."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.deadline: Optional[float] = None
        self.cancelled = False  # cancelado a mano: no se rearma hasta que vuelva la red
        self.done = False
        self._lock = threading.Lock()

    def step(self, now: float, r: Optional[Reading]) -> Optional[str]:
        with self._lock:
            if not self.cfg.shutdown_enabled:
                return None
            if r is not None and not r.on_battery:
                was_armed = self.deadline is not None
                self.deadline = None
                self.cancelled = False
                self.done = False  # permite volver a probar (simulación o tras un fallo)
                return "cancelled" if was_armed else None
            if self.cancelled or self.done:
                return None
            if self.deadline is None:
                if r is not None and should_trigger(self.cfg, r):
                    self.deadline = now + self.cfg.shutdown_grace
                    return "armed"
                return None
            if now >= self.deadline:
                self.done = True
                self.deadline = None
                return "execute"
            return None

    def cancel(self) -> bool:
        """Cancelación manual (botón). True si había una cuenta atrás en marcha."""
        with self._lock:
            if self.deadline is None:
                return False
            self.deadline = None
            self.cancelled = True
            return True

    def describe(self, now: float) -> str:
        c = self.cfg
        if not c.shutdown_enabled:
            return "Apagado automático: desactivado."
        cond = []
        if c.shutdown_on_low_battery:
            cond.append("batería crítica del SAI")
        if c.shutdown_percent > 0:
            cond.append(f"batería ≤ {c.shutdown_percent}%")
        lines = [
            "Apagado automático: ACTIVADO" + (" (modo simulación)" if c.shutdown_dry_run else ""),
            f"Se apaga el equipo, sin red eléctrica, con: {' o '.join(cond) or 'ninguna condición'}.",
            f"Margen de cancelación: {c.shutdown_grace} s.",
        ]
        with self._lock:
            if self.deadline is not None:
                lines.append(f"⏳ Cuenta atrás en marcha: {max(0, int(self.deadline - now))} s.")
            elif self.cancelled:
                lines.append("✋ Cancelado a mano hasta que vuelva la red.")
        return "\n".join(lines)
