"""Unit tests for wifi/iwd_backend.py and wifi/waybar-iwd-qr-payload."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WIFI_DIR = ROOT / "wifi"
sys.path.insert(0, str(WIFI_DIR))

from iwd_backend import (  # noqa: E402
    DEVICE_IFACE,
    KNOWN_NETWORK_IFACE,
    NETWORK_IFACE,
    STATION_IFACE,
    build_snapshot,
    dbm_to_percent,
    format_frequency_band,
    format_iwd_error,
    signal_to_glyph,
)

# Load hyphenated helper script via SourceFileLoader for direct testing
_helper_path = WIFI_DIR / "waybar-iwd-qr-payload"
_loader = importlib.machinery.SourceFileLoader("waybar_iwd_qr_payload", str(_helper_path))
_spec = importlib.util.spec_from_loader("waybar_iwd_qr_payload", _loader)
assert _spec is not None
qr_helper = importlib.util.module_from_spec(_spec)
_loader.exec_module(qr_helper)


class IwdBackendTests(unittest.TestCase):
    def test_signal_and_band_helpers(self) -> None:
        self.assertEqual(dbm_to_percent(-45), 100)
        self.assertEqual(dbm_to_percent(-75), 50)
        self.assertEqual(dbm_to_percent(-105), 0)
        self.assertEqual(format_frequency_band(2437), "2.4 GHz")
        self.assertEqual(format_frequency_band(5500), "5 GHz")
        self.assertEqual(format_frequency_band(6175), "6 GHz")
        self.assertEqual(signal_to_glyph(-45, secured=True), "󰤪")
        self.assertEqual(signal_to_glyph(-45, secured=False), "󰤨")
        self.assertEqual(signal_to_glyph(-85, secured=True), "󰤡")

    def test_error_formatting(self) -> None:
        self.assertIn("8–63", format_iwd_error("net.connman.iwd.InvalidFormat"))
        self.assertIn("canceled", format_iwd_error("net.connman.iwd.Aborted").lower())
        self.assertIn("password", format_iwd_error("net.connman.iwd.Failed", action="connect").lower())

    def test_build_snapshot_orders_connected_saved_and_available(self) -> None:
        managed = {
            "/net/connman/iwd/0/4": {
                DEVICE_IFACE: {
                    "Adapter": "/net/connman/iwd/0",
                    "Name": "wlan0",
                    "Address": "02:00:00:00:00:01",
                    "Powered": True,
                },
                STATION_IFACE: {
                    "State": "connected",
                    "Scanning": False,
                    "ConnectedNetwork": "/net/connman/iwd/0/4/2f6c6162_psk",
                },
            },
            "/net/connman/iwd/0/4/2f6c6162_psk": {
                NETWORK_IFACE: {
                    "Device": "/net/connman/iwd/0/4",
                    "Name": "/lab",
                    "Type": "psk",
                    "Connected": True,
                    "KnownNetwork": "/net/connman/iwd/2f6c6162_psk",
                }
            },
            "/net/connman/iwd/0/4/4775657374_open": {
                NETWORK_IFACE: {
                    "Device": "/net/connman/iwd/0/4",
                    "Name": "Guest",
                    "Type": "open",
                    "Connected": False,
                }
            },
            "/net/connman/iwd/0/4/486f6d65_psk": {
                NETWORK_IFACE: {
                    "Device": "/net/connman/iwd/0/4",
                    "Name": "HomeBackup",
                    "Type": "psk",
                    "Connected": False,
                    "KnownNetwork": "/net/connman/iwd/486f6d65_psk",
                }
            },
            "/net/connman/iwd/2f6c6162_psk": {
                KNOWN_NETWORK_IFACE: {
                    "Name": "/lab",
                    "Type": "psk",
                    "Hidden": False,
                    "LastConnectedTime": "2026-11-28T15:44:39Z",
                }
            },
            "/net/connman/iwd/486f6d65_psk": {
                KNOWN_NETWORK_IFACE: {
                    "Name": "HomeBackup",
                    "Type": "psk",
                    "Hidden": False,
                    "LastConnectedTime": "2026-11-20T10:00:00Z",
                }
            },
            "/net/connman/iwd/4f6666696365_psk": {
                KNOWN_NETWORK_IFACE: {
                    "Name": "Office",
                    "Type": "psk",
                    "Hidden": True,
                    "LastConnectedTime": "2026-11-10T09:00:00Z",
                }
            },
        }
        ordered = [
            ("/net/connman/iwd/0/4/2f6c6162_psk", -4300),
            ("/net/connman/iwd/0/4/4775657374_open", -6000),
            ("/net/connman/iwd/0/4/486f6d65_psk", -7500),
        ]
        snap = build_snapshot(
            managed,
            ordered,
            diagnostics={"Frequency": 5500, "Security": "WPA2-Personal", "RxMode": "802.11ax"},
            ip_address="192.168.1.42",
        )
        assert snap.device is not None
        assert snap.connected is not None
        self.assertEqual(snap.device.ip_address, "192.168.1.42")
        self.assertEqual(snap.connected.name, "/lab")
        self.assertEqual(snap.connected.signal_dbm, -43)
        # Saved networks come before unsaved in available list
        self.assertEqual([n.name for n in snap.available], ["HomeBackup", "Guest"])
        # Out-of-range saved network preserved separately
        self.assertEqual([s.name for s in snap.saved_out_of_range], ["Office"])

    def test_iwd_filename_encoding_and_profile_parsing(self) -> None:
        self.assertEqual(qr_helper.encode_iwd_filename("My_Home-WiFi 5G", "psk"), "My_Home-WiFi 5G.psk")
        self.assertEqual(qr_helper.encode_iwd_filename("/lab", "psk"), "=2f6c6162.psk")
        self.assertEqual(qr_helper.encode_iwd_filename("Cafe!", "open"), "=4361666521.open")
        with self.assertRaises(ValueError):
            qr_helper.encode_iwd_filename("../etc", "8021x")

        self.assertEqual(qr_helper.unescape_iwd_value(r"\shello\\world\t1"), " hello\\world\t1")

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / "=2f6c6162.psk").write_text(
                "[Security]\nPreSharedKey=0123456789abcdef\nPassphrase=\\ssecret\\\\pass\n\n[Settings]\nHidden=true\n",
                encoding="utf-8",
            )
            data = qr_helper.read_iwd_credential("/lab", "psk", state_dir=base)
            self.assertEqual(data["secret"], " secret\\pass")
            self.assertTrue(data["hidden"])
            self.assertFalse(data["is_hex_psk"])

            (base / "OnlyHex.psk").write_text(
                "[Security]\nPreSharedKey=abcdef0123456789\n",
                encoding="utf-8",
            )
            hex_data = qr_helper.read_iwd_credential("OnlyHex", "psk", state_dir=base)
            self.assertEqual(hex_data["secret"], "abcdef0123456789")
            self.assertTrue(hex_data["is_hex_psk"])

            (base / "EncNet.psk").write_text(
                "[Security]\nEncryptedSecurity=deadbeef\n",
                encoding="utf-8",
            )
            with self.assertRaises(RuntimeError):
                qr_helper.read_iwd_credential("EncNet", "psk", state_dir=base)


if __name__ == "__main__":
    unittest.main()
