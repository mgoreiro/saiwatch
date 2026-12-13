# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lectura del estado del SAI. Backends: NUT (upsc), apcupsd (apcaccess) y pmset (macOS)."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Optional


class UpsError(Exception):
    pass


@dataclass
class Reading:
    on_battery: bool
    low_battery: bool = False
    charge: Optional[float] = None      # %
    runtime_s: Optional[int] = None     # segundos de autonomía
    load: Optional[float] = None        # %
    input_v: Optional[float] = None     # V
    model: Optional[str] = None
    raw_status: str = ""
    backend: str = ""


def _run(cmd: list[str], timeout: int = 10) -> str:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise UpsError(f"No se encuentra el comando '{cmd[0]}'")
    except subprocess.TimeoutExpired:
        raise UpsError(f"Timeout ejecutando '{cmd[0]}'")
    if p.returncode != 0:
        raise UpsError((p.stderr or p.stdout).strip() or f"'{cmd[0]}' falló ({p.returncode})")
    return p.stdout


def _num(value: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", value)
    return float(m.group()) if m else None


# --------------------------------------------------------------------- NUT
def parse_nut(text: str) -> Reading:
    d = {}
    for line in text.splitlines():
        k, sep, v = line.partition(":")
        if sep:
            d[k.strip()] = v.strip()
    status = d.get("ups.status", "")
    if not status:
        raise UpsError("NUT no devolvió ups.status")
    flags = status.split()
    runtime = _num(d.get("battery.runtime"))
    return Reading(
        on_battery="OB" in flags,
        low_battery="LB" in flags,
        charge=_num(d.get("battery.charge")),
        runtime_s=int(runtime) if runtime is not None else None,
        load=_num(d.get("ups.load")),
        input_v=_num(d.get("input.voltage")),
        model=d.get("ups.model") or d.get("device.model"),
        raw_status=status,
        backend="nut",
    )


class NutBackend:
    def __init__(self, name: str = ""):
        self.name = name

    def read(self) -> Reading:
        if not self.name:
            first = next((l.strip() for l in _run(["upsc", "-l"]).splitlines() if l.strip()), "")
            if not first:
                raise UpsError("NUT no tiene ningún SAI configurado (upsc -l vacío)")
            self.name = first if "@" in first else f"{first}@localhost"
        return parse_nut(_run(["upsc", self.name]))


# ---------------------------------------------------------------- apcupsd
def parse_apcupsd(text: str) -> Reading:
    d = {}
    for line in text.splitlines():
        k, sep, v = line.partition(":")
        if sep:
            d[k.strip()] = v.strip()
    status = d.get("STATUS", "")
    if not status:
        raise UpsError("apcupsd no devolvió STATUS")
    if "COMMLOST" in status:
        raise UpsError("apcupsd: comunicación con el SAI perdida")
    left = _num(d.get("TIMELEFT"))  # minutos
    return Reading(
        on_battery="ONBATT" in status,
        low_battery="LOWBATT" in status,
        charge=_num(d.get("BCHARGE")),
        runtime_s=int(left * 60) if left is not None else None,
        load=_num(d.get("LOADPCT")),
        input_v=_num(d.get("LINEV")),
        model=d.get("MODEL"),
        raw_status=status,
        backend="apcupsd",
    )


class ApcupsdBackend:
    def read(self) -> Reading:
        return parse_apcupsd(_run(["apcaccess"]))


# ------------------------------------------------------------------ pmset
def parse_pmset(text: str) -> Reading:
    for line in text.splitlines():
        if "InternalBattery" in line or "%" not in line:
            continue
        m = re.search(r"(\d+)%;\s*([^;]+)", line)
        if not m:
            continue
        state = m.group(2).strip().lower()
        rt = re.search(r"(\d+):(\d+) remaining", line)
        name = re.search(r"-(.+?)\s*\(id=", line)
        charge = float(m.group(1))
        return Reading(
            on_battery="discharging" in state,
            charge=charge,
            runtime_s=int(rt.group(1)) * 3600 + int(rt.group(2)) * 60 if rt else None,
            model=name.group(1).strip() if name else None,
            raw_status=state,
            backend="pmset",
        )
    raise UpsError("macOS no reconoce ningún SAI USB (pmset -g batt)")


class PmsetBackend:
    def read(self) -> Reading:
        return parse_pmset(_run(["pmset", "-g", "batt"]))


# -------------------------------------------------------------- selección
def make_backend(kind: str = "auto", nut_name: str = ""):
    kind = kind.lower()
    if kind == "auto":
        if shutil.which("upsc"):
            kind = "nut"
        elif shutil.which("apcaccess"):
            kind = "apcupsd"
        elif sys.platform == "darwin" and shutil.which("pmset"):
            kind = "pmset"
        else:
            raise UpsError(
                "No se encontró ningún backend. Instala NUT (upsc) o apcupsd; en macOS "
                "también vale pmset si el SAI aparece en 'pmset -g batt'."
            )
    if kind == "nut":
        return NutBackend(nut_name)
    if kind == "apcupsd":
        return ApcupsdBackend()
    if kind == "pmset":
        return PmsetBackend()
    raise UpsError(f"Backend desconocido: {kind}")
