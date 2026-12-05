"""Zero-dependency ISO/IEC 18004 QR Code Model 2 encoder (Byte mode, EC Level M)."""

from __future__ import annotations

from dataclasses import dataclass

# GF(256) with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11D).
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_remainder(data: bytes | list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = [0] * ec_len
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        if factor:
            for i in range(ec_len):
                rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


@dataclass(frozen=True)
class _VersionSpec:
    version: int
    total_data_codewords: int
    ec_per_block: int
    # Tuple of (block_count, data_codewords_per_block)
    groups: tuple[tuple[int, int], ...]
    alignment_centers: tuple[int, ...]


# ISO/IEC 18004 Table 9 (EC Level M) and Table E.1 (Alignment pattern centers)
# Versions 1-10 support up to 213 UTF-8 bytes in Byte mode (far beyond Wi-Fi SSID+PSK limits).
_VERSION_SPECS_M: tuple[_VersionSpec, ...] = (
    _VersionSpec(1, 16, 10, ((1, 16),), ()),
    _VersionSpec(2, 28, 16, ((1, 28),), (6, 18)),
    _VersionSpec(3, 44, 26, ((1, 44),), (6, 22)),
    _VersionSpec(4, 64, 18, ((2, 32),), (6, 26)),
    _VersionSpec(5, 86, 24, ((2, 43),), (6, 30)),
    _VersionSpec(6, 108, 16, ((4, 27),), (6, 34)),
    _VersionSpec(7, 124, 18, ((4, 31),), (6, 22, 38)),
    _VersionSpec(8, 154, 22, ((2, 38), (2, 39)), (6, 24, 42)),
    _VersionSpec(9, 182, 22, ((3, 36), (2, 37)), (6, 26, 46)),
    _VersionSpec(10, 216, 26, ((4, 43), (1, 44)), (6, 28, 50)),
)

# EC Level M format indicator is 0b00.
_EC_LEVEL_M_BITS = 0b00


def escape_wifi_qr_field(value: str) -> str:
    """Escape special characters in ZXing / Android / iOS Wi-Fi QR payloads."""
    out: list[str] = []
    for ch in value:
        if ch in ("\\", ";", ",", '"', ":"):
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def build_wifi_qr_payload(
    ssid: str,
    security: str,
    secret: str = "",
    *,
    hidden: bool = False,
) -> str:
    """Build a standard WIFI: QR payload string for Android and iOS cameras."""
    sec = security.lower()
    if sec in ("open", "nopass", "none"):
        t_val = "nopass"
    else:
        t_val = "WPA"
    parts = [f"T:{t_val}", f"S:{escape_wifi_qr_field(ssid)}"]
    if t_val != "nopass":
        parts.append(f"P:{escape_wifi_qr_field(secret)}")
    if hidden:
        parts.append("H:true")
    return "WIFI:" + ";".join(parts) + ";;"


def _select_version(payload_len: int) -> _VersionSpec:
    for spec in _VERSION_SPECS_M:
        char_count_bits = 8 if spec.version <= 9 else 16
        # Mode indicator (4) + char count + payload bytes*8
        bits_needed = 4 + char_count_bits + payload_len * 8
        if bits_needed <= spec.total_data_codewords * 8:
            return spec
    raise ValueError("Payload is too large for QR versions 1-10 (EC level M).")


def _encode_data_codewords(payload: bytes, spec: _VersionSpec) -> list[int]:
    bits: list[int] = []

    def append_bits(val: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bits.append((val >> shift) & 1)

    # Byte mode indicator = 0100
    append_bits(0b0100, 4)
    char_count_bits = 8 if spec.version <= 9 else 16
    append_bits(len(payload), char_count_bits)
    for byte in payload:
        append_bits(byte, 8)

    capacity_bits = spec.total_data_codewords * 8
    # Terminator (up to 4 zero bits)
    terminator = min(4, capacity_bits - len(bits))
    append_bits(0, terminator)
    # Pad to byte boundary
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords: list[int] = []
    for i in range(0, len(bits), 8):
        byte = 0
        for b in bits[i : i + 8]:
            byte = (byte << 1) | b
        codewords.append(byte)

    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(codewords) < spec.total_data_codewords:
        codewords.append(pad_bytes[pad_idx])
        pad_idx ^= 1
    return codewords


def _interleave_blocks(data_codewords: list[int], spec: _VersionSpec) -> list[int]:
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    offset = 0
    for count, block_len in spec.groups:
        for _ in range(count):
            block = data_codewords[offset : offset + block_len]
            offset += block_len
            data_blocks.append(block)
            ec_blocks.append(_rs_remainder(block, spec.ec_per_block))

    result: list[int] = []
    max_data = max(len(b) for b in data_blocks)
    for i in range(max_data):
        for block in data_blocks:
            if i < len(block):
                result.append(block[i])
    for i in range(spec.ec_per_block):
        for block in ec_blocks:
            result.append(block[i])
    return result


def _format_bits(mask: int) -> int:
    data = (_EC_LEVEL_M_BITS << 3) | mask
    rem = data << 10
    for shift in range(14, 9, -1):
        if rem & (1 << shift):
            rem ^= 0x537 << (shift - 10)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version: int) -> int:
    rem = version << 12
    for shift in range(17, 11, -1):
        if rem & (1 << shift):
            rem ^= 0x1F25 << (shift - 12)
    return (version << 12) | rem


def _build_base_matrix(spec: _VersionSpec) -> tuple[list[list[bool]], list[list[bool]]]:
    size = 17 + 4 * spec.version
    modules = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            modules[r][c] = val
            is_func[r][c] = True

    # Timing patterns
    for i in range(size):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    # Three finder patterns + 1-module white separators
    for fr, fc in ((3, 3), (3, size - 4), (size - 4, 3)):
        for dr in range(-4, 5):
            for dc in range(-4, 5):
                dist = max(abs(dr), abs(dc))
                val = dist != 2 and dist != 4
                set_func(fr + dr, fc + dc, val)

    # Alignment patterns
    centers = spec.alignment_centers
    for r in centers:
        for c in centers:
            if (r == 6 and c == 6) or (r == 6 and c == centers[-1]) or (r == centers[-1] and c == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    set_func(r + dr, c + dc, max(abs(dr), abs(dc)) != 1)

    # Reserve format info areas (filled per mask)
    for i in range(9):
        if i != 6:
            set_func(8, i, False)
            set_func(i, 8, False)
    for i in range(8):
        set_func(8, size - 1 - i, False)
        set_func(size - 1 - i, 8, False)
    # Dark module (always black)
    set_func(size - 8, 8, True)

    # Version info for Version >= 7
    if spec.version >= 7:
        vbits = _version_bits(spec.version)
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            a = size - 11 + (i % 3)
            b = i // 3
            set_func(a, b, bit)
            set_func(b, a, bit)

    return modules, is_func


def _place_codewords(
    modules: list[list[bool]],
    is_func: list[list[bool]],
    codewords: list[int],
) -> None:
    size = len(modules)
    bit_idx = 0
    total_bits = len(codewords) * 8
    upward = True
    col = size - 1
    while col >= 1:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[row][c]:
                    if bit_idx < total_bits:
                        byte = codewords[bit_idx >> 3]
                        bit = bool((byte >> (7 - (bit_idx & 7))) & 1)
                        modules[row][c] = bit
                        bit_idx += 1
                    else:
                        modules[row][c] = False
        upward = not upward
        col -= 2


def _apply_mask_and_format(
    base_modules: list[list[bool]],
    is_func: list[list[bool]],
    mask: int,
) -> list[list[bool]]:
    size = len(base_modules)
    out = [row[:] for row in base_modules]
    for r in range(size):
        for c in range(size):
            if is_func[r][c]:
                continue
            if mask == 0:
                invert = (r + c) % 2 == 0
            elif mask == 1:
                invert = r % 2 == 0
            elif mask == 2:
                invert = c % 3 == 0
            elif mask == 3:
                invert = (r + c) % 3 == 0
            elif mask == 4:
                invert = (r // 2 + c // 3) % 2 == 0
            elif mask == 5:
                invert = (r * c) % 2 + (r * c) % 3 == 0
            elif mask == 6:
                invert = ((r * c) % 2 + (r * c) % 3) % 2 == 0
            else:
                invert = ((r + c) % 2 + (r * c) % 3) % 2 == 0
            if invert:
                out[r][c] = not out[r][c]

    fbits = _format_bits(mask)
    # First copy around top-left finder
    for i in range(6):
        out[8][i] = bool((fbits >> (14 - i)) & 1)
    out[8][7] = bool((fbits >> 8) & 1)
    out[8][8] = bool((fbits >> 7) & 1)
    out[7][8] = bool((fbits >> 6) & 1)
    for i in range(9, 15):
        out[14 - i][8] = bool((fbits >> (14 - i)) & 1)

    # Second copy split between bottom-left and top-right finders
    for i in range(8):
        out[8][size - 1 - i] = bool((fbits >> i) & 1)
    for i in range(7):
        out[size - 7 + i][8] = bool((fbits >> (8 + i)) & 1)
    out[size - 8][8] = True
    return out


def _penalty_score(modules: list[list[bool]]) -> int:
    size = len(modules)
    score = 0

    # Rule 1: 5+ consecutive same-color modules in rows and columns
    for line_iter in (
        (modules[r] for r in range(size)),
        ([modules[r][c] for r in range(size)] for c in range(size)),
    ):
        for line in line_iter:
            run_color = line[0]
            run_len = 1
            for val in line[1:]:
                if val == run_color:
                    run_len += 1
                else:
                    if run_len >= 5:
                        score += 3 + (run_len - 5)
                    run_color = val
                    run_len = 1
            if run_len >= 5:
                score += 3 + (run_len - 5)

    # Rule 2: 2x2 blocks of same color
    for r in range(size - 1):
        row0 = modules[r]
        row1 = modules[r + 1]
        for c in range(size - 1):
            v = row0[c]
            if v == row0[c + 1] == row1[c] == row1[c + 1]:
                score += 3

    # Rule 3: Finder-like 1:1:3:1:1 patterns with 4-module white margin
    pat1 = (True, False, True, True, True, False, True, False, False, False, False)
    pat2 = (False, False, False, False, True, False, True, True, True, False, True)
    for line_iter in (
        (modules[r] for r in range(size)),
        ([modules[r][c] for r in range(size)] for c in range(size)),
    ):
        for line in line_iter:
            tline = tuple(line)
            for i in range(size - 10):
                seg = tline[i : i + 11]
                if seg == pat1 or seg == pat2:
                    score += 40

    # Rule 4: Balance of dark vs light modules
    dark = sum(1 for row in modules for cell in row if cell)
    total = size * size
    k = abs(dark * 20 - total * 10) // total
    score += k * 10
    return score


def encode_qr(text: str) -> list[list[bool]]:
    """Encode a UTF-8 string into a QR Code Model 2 boolean matrix (True = dark)."""
    payload = text.encode("utf-8")
    spec = _select_version(len(payload))
    data_cw = _encode_data_codewords(payload, spec)
    all_cw = _interleave_blocks(data_cw, spec)
    base, is_func = _build_base_matrix(spec)
    _place_codewords(base, is_func, all_cw)

    best_matrix: list[list[bool]] | None = None
    best_score = 1 << 60
    for mask in range(8):
        cand = _apply_mask_and_format(base, is_func, mask)
        score = _penalty_score(cand)
        if score < best_score:
            best_score = score
            best_matrix = cand
    assert best_matrix is not None
    return best_matrix


def render_qr_rgba(
    matrix: list[list[bool]],
    *,
    target_px: int = 216,
    quiet_modules: int = 4,
    dark_rgba: tuple[int, int, int, int] = (17, 17, 27, 255),
    light_rgba: tuple[int, int, int, int] = (255, 255, 255, 255),
) -> tuple[int, int, bytes]:
    """Render a QR boolean matrix to an exact integer-scaled RGBA buffer."""
    size = len(matrix)
    total_modules = size + 2 * quiet_modules
    scale = max(2, target_px // total_modules)
    img_px = total_modules * scale

    dark_pixel = bytes(dark_rgba)
    light_pixel = bytes(light_rgba)
    quiet_row = light_pixel * img_px

    rows: list[bytes] = []
    for _ in range(quiet_modules * scale):
        rows.append(quiet_row)

    quiet_side = light_pixel * (quiet_modules * scale)
    dark_mod = dark_pixel * scale
    light_mod = light_pixel * scale

    for row in matrix:
        line = bytearray(quiet_side)
        for cell in row:
            line.extend(dark_mod if cell else light_mod)
        line.extend(quiet_side)
        line_bytes = bytes(line)
        for _ in range(scale):
            rows.append(line_bytes)

    for _ in range(quiet_modules * scale):
        rows.append(quiet_row)

    return img_px, img_px, b"".join(rows)
