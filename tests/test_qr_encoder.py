"""Unit tests for wifi/qr_encoder.py (ISO/IEC 18004 Byte mode, EC Level M)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "wifi"))

from qr_encoder import (  # noqa: E402
    _format_bits,
    _rs_remainder,
    _version_bits,
    build_wifi_qr_payload,
    encode_qr,
    escape_wifi_qr_field,
    render_qr_rgba,
)


class QrEncoderTests(unittest.TestCase):
    def test_wifi_qr_escaping_and_payload(self) -> None:
        self.assertEqual(escape_wifi_qr_field("Home/5G"), "Home/5G")
        self.assertEqual(escape_wifi_qr_field(r'a;b,c:d"e\f'), r'a\;b\,c\:d\"e\\f')
        self.assertEqual(
            build_wifi_qr_payload("Home/5G", "psk", "my:pass;word"),
            r"WIFI:T:WPA;S:Home/5G;P:my\:pass\;word;;",
        )
        self.assertEqual(
            build_wifi_qr_payload("GuestNet", "open"),
            "WIFI:T:nopass;S:GuestNet;;",
        )
        self.assertEqual(
            build_wifi_qr_payload("Secret", "psk", "12345678", hidden=True),
            "WIFI:T:WPA;S:Secret;P:12345678;H:true;;",
        )

    def test_format_and_version_bch_bits(self) -> None:
        # ISO/IEC 18004 Annex C: EC level M (00) + mask 0..7
        expected_m = [0x5412, 0x5125, 0x5E7C, 0x5B4B, 0x45F9, 0x40CE, 0x4F97, 0x4AA0]
        for mask, expected in enumerate(expected_m):
            self.assertEqual(_format_bits(mask), expected)
        # ISO/IEC 18004 Annex D: Version 7..10
        self.assertEqual(_version_bits(7), 0x07C94)
        self.assertEqual(_version_bits(8), 0x085BC)
        self.assertEqual(_version_bits(9), 0x09A99)
        self.assertEqual(_version_bits(10), 0x0A4D3)

    def test_rs_remainder_iso_vector(self) -> None:
        # ISO/IEC 18004 Annex I Version 1-M: 16 data codewords -> 10 EC codewords
        data = [
            0x10, 0x20, 0x0C, 0x56, 0x61, 0x80, 0xEC, 0x11,
            0xEC, 0x11, 0xEC, 0x11, 0xEC, 0x11, 0xEC, 0x11,
        ]
        expected_ec = [0xA5, 0x24, 0xD4, 0xC1, 0xED, 0x36, 0xC7, 0x87, 0x2C, 0x55]
        self.assertEqual(_rs_remainder(data, 10), expected_ec)

    def test_encode_versions_1_through_10(self) -> None:
        lengths = [10, 20, 36, 56, 76, 98, 118, 145, 172, 200]
        for idx, length in enumerate(lengths, start=1):
            matrix = encode_qr("A" * length)
            expected_size = 17 + 4 * idx
            self.assertEqual(len(matrix), expected_size)
            self.assertEqual(len(matrix[0]), expected_size)
            # Top-left finder pattern center 3x3 is dark
            for r in range(2, 5):
                for c in range(2, 5):
                    self.assertTrue(matrix[r][c])
            # Dark module at (size - 8, 8)
            self.assertTrue(matrix[expected_size - 8][8])

    def test_render_rgba_dimensions_and_quiet_zone(self) -> None:
        matrix = encode_qr("WIFI:T:WPA;S:Home-5G;P:testpassword123;;")
        w, h, buf = render_qr_rgba(matrix, target_px=216, quiet_modules=4)
        self.assertEqual(w, h)
        self.assertEqual(len(buf), w * h * 4)
        # Top-left pixel is pure white quiet zone
        self.assertEqual(buf[:4], bytes((255, 255, 255, 255)))


if __name__ == "__main__":
    unittest.main()
