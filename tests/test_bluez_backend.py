"""Unit tests for bluetooth/bluez_backend.py."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bluetooth"))

from bluez_backend import (  # noqa: E402
    ADAPTER_IFACE,
    BATTERY_IFACE,
    DEVICE_IFACE,
    build_snapshot,
    format_bluez_error,
    format_rssi,
    is_mac_like_name,
    map_icon_glyph,
    map_icon_name,
)


class BlueZBackendTests(unittest.TestCase):
    def test_mac_like_name_detection(self) -> None:
        self.assertTrue(is_mac_like_name("02-11-22-33-44-55"))
        self.assertTrue(is_mac_like_name("02:11:22:33:44:55"))
        self.assertTrue(is_mac_like_name("021122334455", "02:11:22:33:44:55"))
        self.assertTrue(is_mac_like_name(""))
        self.assertFalse(is_mac_like_name("Wireless Controller", "02:11:22:33:44:55"))
        self.assertFalse(is_mac_like_name("Studio Headphones"))

    def test_icon_mapping(self) -> None:
        self.assertEqual(map_icon_name("input-gaming"), "input-gaming-symbolic")
        self.assertEqual(map_icon_name("audio-headphones"), "audio-headphones-symbolic")
        self.assertEqual(map_icon_name("audio-headset-foo"), "audio-headset-symbolic")
        self.assertEqual(map_icon_name("unknown-device"), "bluetooth-symbolic")
        self.assertEqual(map_icon_name(""), "bluetooth-symbolic")
        self.assertEqual(map_icon_glyph("input-gaming"), "󰊴")
        self.assertEqual(map_icon_glyph("audio-headphones"), "󰋋")
        self.assertEqual(map_icon_glyph("unknown-device"), "󰂯")
        self.assertEqual(map_icon_glyph(""), "󰂯")

    def test_rssi_formatting(self) -> None:
        self.assertEqual(format_rssi(-46), "Very close")
        self.assertEqual(format_rssi(-65), "Strong signal")
        self.assertEqual(format_rssi(-80), "Nearby")
        self.assertEqual(format_rssi(-92), "Weak signal")
        self.assertEqual(format_rssi(None), "")

    def test_error_formatting(self) -> None:
        self.assertIn("pairing mode", format_bluez_error("GDBus.Error:org.bluez.Error.AuthenticationFailed: Auth Failed"))
        self.assertIn("canceled", format_bluez_error("org.bluez.Error.AuthenticationCanceled").lower())
        self.assertIn("timed out", format_bluez_error("GDBus.Error:org.bluez.Error.Failed: le-connection-abort-by-local"))
        self.assertIn("powered on", format_bluez_error("br-connection-page-timeout"))
        self.assertIn("connect", format_bluez_error("org.bluez.Error.Failed", action="connect").lower())

    def test_build_snapshot_groups_sorts_and_filters(self) -> None:
        managed = {
            "/org/bluez/hci0": {
                ADAPTER_IFACE: {
                    "Address": "02:00:00:00:00:01",
                    "Alias": "linux-desktop",
                    "Powered": True,
                    "Discovering": False,
                    "Pairable": False,
                }
            },
            "/org/bluez/hci0/dev_02_11_22_33_44_55": {
                DEVICE_IFACE: {
                    "Adapter": "/org/bluez/hci0",
                    "Address": "02:11:22:33:44:55",
                    "Name": "Wireless Controller",
                    "Alias": "Wireless Controller",
                    "Icon": "input-gaming",
                    "Paired": True,
                    "Bonded": True,
                    "Trusted": True,
                    "Connected": True,
                    "Blocked": False,
                    "RSSI": -46,
                },
                BATTERY_IFACE: {"Percentage": 84},
            },
            "/org/bluez/hci0/dev_02_22_33_44_55_66": {
                DEVICE_IFACE: {
                    "Adapter": "/org/bluez/hci0",
                    "Address": "02:22:33:44:55:66",
                    "Name": "Studio Headphones",
                    "Alias": "Studio Headphones",
                    "Icon": "audio-headphones",
                    "Paired": True,
                    "Bonded": True,
                    "Trusted": True,
                    "Connected": False,
                    "Blocked": False,
                }
            },
            "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_01": {
                DEVICE_IFACE: {
                    "Adapter": "/org/bluez/hci0",
                    "Address": "AA:BB:CC:DD:EE:01",
                    "Name": "Desk Speaker",
                    "Alias": "Desk Speaker",
                    "Icon": "audio-speakers",
                    "Paired": False,
                    "Connected": False,
                    "Blocked": False,
                    "RSSI": -88,
                }
            },
            "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_02": {
                DEVICE_IFACE: {
                    "Adapter": "/org/bluez/hci0",
                    "Address": "AA:BB:CC:DD:EE:02",
                    "Name": "Mechanical Keyboard",
                    "Alias": "Mechanical Keyboard",
                    "Icon": "input-keyboard",
                    "Paired": False,
                    "Connected": False,
                    "Blocked": False,
                    "RSSI": -50,
                }
            },
            "/org/bluez/hci0/dev_02_AA_BB_CC_DD_EE": {
                DEVICE_IFACE: {
                    "Adapter": "/org/bluez/hci0",
                    "Address": "02:AA:BB:CC:DD:EE",
                    "Alias": "02-AA-BB-CC-DD-EE",
                    "Paired": False,
                    "Connected": False,
                    "Blocked": False,
                    "RSSI": -60,
                }
            },
            "/org/bluez/hci0/dev_02_99_99_99_99_99": {
                DEVICE_IFACE: {
                    "Adapter": "/org/bluez/hci0",
                    "Address": "02:99:99:99:99:99",
                    "Name": "Blocked Phone",
                    "Alias": "Blocked Phone",
                    "Paired": False,
                    "Connected": False,
                    "Blocked": True,
                    "RSSI": -40,
                }
            },
        }

        snap = build_snapshot(managed, show_unnamed=False)
        assert snap.adapter is not None
        self.assertEqual(snap.adapter.alias, "linux-desktop")
        self.assertEqual([d.display_name for d in snap.connected], ["Wireless Controller"])
        self.assertEqual(snap.connected[0].battery, 84)
        self.assertEqual([d.display_name for d in snap.paired], ["Studio Headphones"])
        # Nearby sorted by strongest RSSI first; unnamed & blocked excluded.
        self.assertEqual([d.display_name for d in snap.nearby], ["Mechanical Keyboard", "Desk Speaker"])
        self.assertEqual(snap.unnamed_nearby_count, 1)

        snap_all = build_snapshot(managed, show_unnamed=True)
        self.assertEqual(
            [d.display_name for d in snap_all.nearby],
            ["Mechanical Keyboard", "Desk Speaker", "02-AA-BB-CC-DD-EE"],
        )

    def test_empty_adapter_snapshot(self) -> None:
        snap = build_snapshot({})
        self.assertIsNone(snap.adapter)
        self.assertEqual(snap.connected, ())
        self.assertEqual(snap.paired, ())
        self.assertEqual(snap.nearby, ())


if __name__ == "__main__":
    unittest.main()
