# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
import struct
import time
from datetime import datetime
import unittest
import zlib

from saiwatch import charts
from saiwatch.config import parse_weekday
from saiwatch.monitor import (
    detect_events, fmt_duration, format_history, format_status, format_summary, format_weekly, last_scheduled,
)
from saiwatch.config import Config
from saiwatch.shutdown import Guard, build_command, should_trigger
from saiwatch.store import Store
from saiwatch.ups import Reading
from saiwatch.ups import UpsError, parse_apcupsd, parse_nut, parse_pmset

NUT = """battery.charge: 87
battery.runtime: 1500
ups.load: 22
ups.status: OB DISCHRG
input.voltage: 0.0
ups.model: Back-UPS ES 700
"""

APC = """MODEL    : Back-UPS ES 700
STATUS   : ONLINE LOWBATT
LINEV    : 231.0 Volts
LOADPCT  : 18.0 Percent
BCHARGE  : 100.0 Percent
TIMELEFT : 25.5 Minutes
"""

PMSET_BATT = """Now drawing from 'UPS Power'
 -InternalBattery-0 (id=1234)\t80%; discharging; 3:00 remaining present: true
 -CyberPower CP1500 (id=5678)\t90%; discharging; 0:42 remaining present: true
"""

PMSET_AC = """Now drawing from 'AC Power'
 -CyberPower CP1500 (id=5678)\t100%; charged; 0:00 remaining present: true
"""


class Parsers(unittest.TestCase):
    def test_nut(self):
        r = parse_nut(NUT)
        self.assertTrue(r.on_battery)
        self.assertFalse(r.low_battery)
        self.assertEqual((r.charge, r.runtime_s, r.load), (87, 1500, 22))

    def test_nut_empty(self):
        with self.assertRaises(UpsError):
            parse_nut("battery.charge: 1")

    def test_apcupsd(self):
        r = parse_apcupsd(APC)
        self.assertFalse(r.on_battery)
        self.assertTrue(r.low_battery)
        self.assertEqual(r.runtime_s, 1530)

    def test_pmset_ignores_internal_battery(self):
        r = parse_pmset(PMSET_BATT)
        self.assertTrue(r.on_battery)
        self.assertEqual(r.charge, 90)
        self.assertEqual(r.runtime_s, 42 * 60)
        self.assertEqual(r.model, "CyberPower CP1500")

    def test_pmset_ac(self):
        self.assertFalse(parse_pmset(PMSET_AC).on_battery)

    def test_pmset_none(self):
        with self.assertRaises(UpsError):
            parse_pmset("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t50%; charging\n")


class Events(unittest.TestCase):
    def setUp(self):
        self.ok = parse_apcupsd(APC.replace("ONLINE LOWBATT", "ONLINE"))
        self.ob = parse_nut(NUT)

    def test_transitions(self):
        self.assertEqual(detect_events(None, self.ob, 30), [])
        ev = detect_events(self.ok, self.ob, 30)[0]
        self.assertEqual(ev.kind, "corte")
        self.assertIn("Corte", ev.text)
        ev = detect_events(self.ob, self.ok, 30, outage_s=240)[0]
        self.assertEqual((ev.kind, ev.duration_s), ("red_ok", 240))
        self.assertIn("4 min", ev.text)
        self.assertEqual(detect_events(self.ok, self.ok, 30), [])

    def test_threshold_and_low(self):
        a = parse_nut(NUT.replace("87", "35"))
        b = parse_nut(NUT.replace("87", "29"))
        self.assertIn("30%", detect_events(a, b, 30)[0].text)
        self.assertEqual(detect_events(b, b, 30), [])
        low = parse_nut(NUT.replace("OB DISCHRG", "OB LB"))
        self.assertIn("agotada", detect_events(b, low, 30)[0].text)

    def test_format(self):
        self.assertIn("25 min", format_status(self.ob))


class StoreAndReports(unittest.TestCase):
    def test_store(self):
        st = Store(":memory:")
        st.add_sample(100, 90.0, False)
        st.add_sample(160, 85.0, True)
        st.add_event(100, "corte", 90.0)
        st.add_event(400, "red_ok", 80.0, 300)
        self.assertEqual(len(st.samples_since(150)), 1)
        self.assertEqual(st.events_last(1)[0][1], "red_ok")
        self.assertEqual(st.last_event_ts("corte"), 100)
        self.assertEqual(st.first_ts(), 100)
        st.prune(150)
        self.assertEqual(len(st.samples_since(0)), 1)
        self.assertEqual(st.events_last(10)[0][1], "red_ok")

    def test_reports(self):
        rows = [(400, "red_ok", 80.0, 300), (100, "corte", 90.0, None)]
        h = format_history(rows)
        self.assertIn("corte de 5 min", h)
        self.assertIn("(90%)", h)
        s = format_summary(list(reversed(rows)), 30, 50)
        self.assertIn("Cortes de corriente: 1", s)
        self.assertIn("5 min", s)
        self.assertIn("0", format_summary([], 30, None))
        self.assertEqual(fmt_duration(45), "45 s")
        self.assertEqual(fmt_duration(3900), "1 h 5 min")


class Chart(unittest.TestCase):
    def test_png_valid(self):
        t1 = 100000
        samples = [(t1 - 3600 + i * 60, 100 - i * 0.5, 20 <= i < 30) for i in range(60)]
        png = charts.render(samples, t1 - 3600, t1, width=320, height=160)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", png[16:24])
        self.assertEqual((w, h), (320, 160))
        idat = png[png.index(b"IDAT") + 4:png.index(b"IEND") - 8]
        self.assertEqual(len(zlib.decompress(idat)), h * (1 + w * 3))


def R(on_battery=True, charge=80.0, low=False):
    return Reading(on_battery=on_battery, charge=charge, low_battery=low)


class ShutdownGuard(unittest.TestCase):
    def cfg(self, **kw):
        c = Config(shutdown_enabled=True, shutdown_percent=10, shutdown_grace=60)
        for k, v in kw.items():
            setattr(c, k, v)
        return c

    def test_trigger_rules(self):
        c = self.cfg()
        self.assertFalse(should_trigger(c, R(True, 50)))
        self.assertTrue(should_trigger(c, R(True, 10)))
        self.assertTrue(should_trigger(c, R(True, 50, low=True)))
        self.assertFalse(should_trigger(c, R(False, 5, low=True)))   # con red nunca
        self.assertFalse(should_trigger(self.cfg(shutdown_enabled=False), R(True, 1)))
        self.assertFalse(should_trigger(self.cfg(shutdown_percent=0, shutdown_on_low_battery=False), R(True, 1)))
        self.assertFalse(should_trigger(c, R(True, None)))

    def test_countdown_executes(self):
        g = Guard(self.cfg())
        self.assertIsNone(g.step(0, R(True, 50)))
        self.assertEqual(g.step(10, R(True, 9)), "armed")
        self.assertIsNone(g.step(40, R(True, 8)))
        self.assertEqual(g.step(70, R(True, 7)), "execute")
        self.assertIsNone(g.step(80, R(True, 6)))        # no repite

    def test_mains_returns_cancels(self):
        g = Guard(self.cfg())
        g.step(0, R(True, 9))
        self.assertEqual(g.step(20, R(False, 9)), "cancelled")
        self.assertEqual(g.step(30, R(True, 9)), "armed")  # vuelve a armarse en otro corte

    def test_manual_cancel(self):
        g = Guard(self.cfg())
        self.assertFalse(g.cancel())
        g.step(0, R(True, 9))
        self.assertTrue(g.cancel())
        self.assertIsNone(g.step(100, R(True, 5)))       # no rearma sin red
        self.assertIsNone(g.step(110, R(False, 5)))
        self.assertEqual(g.step(120, R(True, 5)), "armed")

    def test_comms_lost_while_armed_still_executes(self):
        g = Guard(self.cfg())
        g.step(0, R(True, 9))
        self.assertIsNone(g.step(30, None))
        self.assertEqual(g.step(61, None), "execute")

    def test_never_arms_without_reading(self):
        self.assertIsNone(Guard(self.cfg()).step(0, None))

    def test_disabled(self):
        self.assertIsNone(Guard(self.cfg(shutdown_enabled=False)).step(0, R(True, 1)))

    def test_command(self):
        cmd = build_command()
        self.assertEqual(cmd[-2:], ["-h", "now"])
        self.assertTrue(cmd[-3].endswith("shutdown"))


class Weekly(unittest.TestCase):
    def test_last_scheduled(self):
        wed = datetime(2026, 12, 16, 12, 0).timestamp()           # miércoles 12:00
        mon = datetime.fromtimestamp(last_scheduled(wed, 0, 9))
        self.assertEqual((mon.weekday(), mon.hour, mon.day), (0, 9, 14))
        same_day_early = datetime(2026, 12, 14, 8, 0).timestamp()  # lunes 8:00, aún no toca
        self.assertEqual(datetime.fromtimestamp(last_scheduled(same_day_early, 0, 9)).day, 7)
        same_day_late = datetime(2026, 12, 14, 9, 30).timestamp()
        self.assertEqual(datetime.fromtimestamp(last_scheduled(same_day_late, 0, 9)).day, 14)

    def test_parse_weekday(self):
        self.assertEqual([parse_weekday(x) for x in ("lunes", "Sun", "3", "sábado")], [0, 6, 3, 5])
        with self.assertRaises(SystemExit):
            parse_weekday("xyz")

    def test_format_weekly(self):
        now = time.time()
        samples = [(now - 3600 + i * 60, 100.0 - (i if i < 20 else 0), 5 <= i < 10) for i in range(60)]
        ev = [(now - 100, "corte", 90.0, None), (now - 50, "red_ok", 80.0, 120), (now - 40, "bateria_baja", 25.0, None)]
        t = format_weekly(ev, samples, now)
        self.assertIn("Cortes de corriente: 1", t)
        self.assertIn("2 min", t)
        self.assertIn("91.67 %", t)
        self.assertIn("Batería mínima: 81%", t)
        self.assertIn("batería baja: 1", t)
        self.assertIn("0 🎉", format_weekly([], samples, now))

    def test_meta(self):
        st = Store(":memory:")
        self.assertIsNone(st.get_meta("k"))
        st.set_meta("k", "1")
        st.set_meta("k", "2")
        self.assertEqual(st.get_meta("k"), "2")


if __name__ == "__main__":
    unittest.main()
