"""Aircraft registry, pairing codes, device tokens and QR labels (PLAN-Simplify D2, D16, D17).

    python -m aerolink.service.devices provision unit-01 --callsign N123AL [--site https://aerolink.example]
    python -m aerolink.service.devices rotate unit-01 [--site ...]
    python -m aerolink.service.devices rotate-token unit-01
    python -m aerolink.service.devices list

``provision`` registers a physical unit (kind ``unit``): it prints the pairing code and the device token **once**
(only their hashes are stored) and writes the unit's QR label (SVG and PNG, the callsign printed under the code) for
``{site}/device/{id}?code={code}``. The token goes into the unit's firmware: ``Authorization: Bearer <token>`` on
``POST /api/telemetry``. ``rotate`` makes a new pairing code and signs every screen out; ``rotate-token`` a new token.

Demo aircraft (kind ``demo``, parked simulator aircraft) are registered by the service at startup. Their pairing code is
derived from ``PAIRING_SECRET``, the aircraft id and a rotation counter, so it is the same after every restart
(``demo_code``) and Ops can always show its QR; rotating bumps the counter.

``<site>`` comes from ``--site`` or the ``AEROLINK_SITE`` environment variable.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import os
import re
import secrets
import struct
import zlib
from pathlib import Path
from typing import Any

import segno

from aerolink.service import pairing
from aerolink.service.settings import REPO, Settings
from aerolink.service.store import Store

DEFAULT_LABEL_DIR = REPO / "labels"
CALLSIGN_RE = re.compile(r"^[A-Z0-9-]{2,10}$")
AIRCRAFT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,31}$")


def validate_callsign(raw: str) -> str:
    """The callsign in upper case, or ValueError. 2-10 characters: A-Z, 0-9, '-'."""
    c = raw.strip().upper()
    if not CALLSIGN_RE.match(c):
        raise ValueError("callsign must be 2-10 characters: A-Z, 0-9 or '-'")
    return c


def demo_callsign(aircraft_id: str) -> str:
    """``demo-01`` -> ``DEMO01``."""
    return aircraft_id.upper().replace("-", "")[:10]


def demo_code(secret: str, aircraft_id: str, counter: int = 0) -> str:
    """A demo aircraft's pairing code: HMAC-SHA256(PAIRING_SECRET, id:counter), 10 base32 characters. Stable across
    restarts; rotating bumps the counter."""
    mac = hmac.new(secret.encode(), f"aerolink-pairing:{aircraft_id}:{counter}".encode(), hashlib.sha256).digest()
    return base64.b32encode(mac)[: pairing.CODE_LENGTH].decode()


def new_device_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def qr_svg(url: str) -> str:
    """The pairing URL as an SVG QR code (segno). Contains the code: serve it to Ops only."""
    import io

    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=8, border=4, xmldecl=False, svgns=True)
    return buf.getvalue().decode()


# 5x7 pixel font for the label text (A-Z, 0-9, '-'): no font files or image library needed.
_FONT = {
    "0": "01110 10001 10011 10101 11001 10001 01110", "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00010 00100 01000 11111", "3": "11110 00001 00001 01110 00001 00001 11110",
    "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "00110 01000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00010 01100",
    "A": "01110 10001 10001 11111 10001 10001 10001", "B": "11110 10001 10001 11110 10001 10001 11110",
    "C": "01110 10001 10000 10000 10000 10001 01110", "D": "11100 10010 10001 10001 10001 10010 11100",
    "E": "11111 10000 10000 11110 10000 10000 11111", "F": "11111 10000 10000 11110 10000 10000 10000",
    "G": "01110 10001 10000 10111 10001 10001 01111", "H": "10001 10001 10001 11111 10001 10001 10001",
    "I": "01110 00100 00100 00100 00100 00100 01110", "J": "00111 00010 00010 00010 00010 10010 01100",
    "K": "10001 10010 10100 11000 10100 10010 10001", "L": "10000 10000 10000 10000 10000 10000 11111",
    "M": "10001 11011 10101 10101 10001 10001 10001", "N": "10001 10001 11001 10101 10011 10001 10001",
    "O": "01110 10001 10001 10001 10001 10001 01110", "P": "11110 10001 10001 11110 10000 10000 10000",
    "Q": "01110 10001 10001 10001 10101 10010 01101", "R": "11110 10001 10001 11110 10100 10010 10001",
    "S": "01111 10000 10000 01110 00001 00001 11110", "T": "11111 00100 00100 00100 00100 00100 00100",
    "U": "10001 10001 10001 10001 10001 10001 01110", "V": "10001 10001 10001 10001 10001 01010 00100",
    "W": "10001 10001 10001 10101 10101 10101 01010", "X": "10001 10001 01010 00100 01010 10001 10001",
    "Y": "10001 10001 01010 00100 00100 00100 00100", "Z": "11111 00001 00010 00100 01000 10000 11111",
    "-": "00000 00000 00000 11111 00000 00000 00000",
}  # fmt: skip


def pairing_url(site: str, device_id: str, code: str) -> str:
    site = site.strip().rstrip("/")
    if "://" not in site:
        site = f"https://{site}"
    return f"{site}/device/{device_id}?code={code}"


def label_raster(url: str, callsign: str | None, scale: int = 10, border: int = 4) -> list[bytearray]:
    """The label as rows of 0/1 pixels: the QR code and, centred under it, the callsign in a bitmap font."""
    modules = segno.make(url, error="m").matrix
    n = len(modules)
    width = (n + 2 * border) * scale
    text = (callsign or "").upper()
    px = 0
    if text:  # glyph pixel: as big as fits the width (at most 1.2 modules), 6 columns per character
        px = max(1, min(int(scale * 1.2), (width - 2 * scale) // (6 * len(text))))
    text_h = 7 * px + 2 * scale if text else 0
    height = (n + 2 * border) * scale + text_h
    rows = [bytearray(width) for _ in range(height)]
    for y, line in enumerate(modules):
        for x, bit in enumerate(line):
            if bit:
                for dy in range(scale):
                    r = rows[(y + border) * scale + dy]
                    r[(x + border) * scale : (x + border + 1) * scale] = b"\x01" * scale
    if text:
        total = len(text) * 6 * px - px
        x0, y0 = (width - total) // 2, (n + 2 * border) * scale + scale  # below the QR code's own quiet zone
        for ci, ch in enumerate(text):
            for gy, glyph_row in enumerate(_FONT[ch].split()):
                for gx, bit in enumerate(glyph_row):
                    if bit == "1":
                        for dy in range(px):
                            start = x0 + (ci * 6 + gx) * px
                            rows[y0 + gy * px + dy][start : start + px] = b"\x01" * px
    return rows


def _png(rows: list[bytearray]) -> bytes:
    """8-bit greyscale PNG (1 = black), written with zlib only."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    raw = b"".join(b"\x00" + bytes(0 if v else 255 for v in r) for r in rows)
    head = struct.pack(">IIBBBBB", len(rows[0]), len(rows), 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def _svg(rows: list[bytearray], display_scale: float = 0.8) -> str:
    """One path of horizontal runs; ``shape-rendering`` keeps the edges sharp for printing."""
    w, h = len(rows[0]), len(rows)
    d = []
    for y, r in enumerate(rows):
        x = 0
        while x < w:
            if r[x]:
                start = x
                while x < w and r[x]:
                    x += 1
                d.append(f"M{start} {y}h{x - start}v1h-{x - start}z")
            else:
                x += 1
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{round(w * display_scale)}" '
        f'height="{round(h * display_scale)}" shape-rendering="crispEdges"><rect width="{w}" height="{h}" fill="#fff"/>'
        f'<path d="{"".join(d)}" fill="#000"/></svg>\n'
    )


def write_label(url: str, device_id: str, out_dir: Path, callsign: str | None = None) -> list[Path]:
    """QR label as SVG (print) and PNG (screen), the callsign printed under the code. The files contain the pairing
    code: keep them private."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = label_raster(url, callsign)
    svg, png = out_dir / f"{device_id}.svg", out_dir / f"{device_id}.png"
    svg.write_text(_svg(rows))
    png.write_bytes(_png(rows))
    return [svg, png]


async def set_new_code(store: Store, aircraft_id: str) -> str | None:
    """New random pairing code for a registered aircraft (stored as a hash); ends its sessions. None if unknown."""
    code = pairing.new_code()
    code_hash, salt = await asyncio.to_thread(pairing.make_hash, code)
    return code if await store.set_pairing(aircraft_id, code_hash, salt) else None


async def provision(store: Store, aircraft_id: str, callsign: str, site: str, out_dir: Path) -> dict[str, Any]:
    """Register a physical unit and make its pairing code, device token and label. ValueError on bad input."""
    if not AIRCRAFT_ID_RE.match(aircraft_id):
        raise ValueError("aircraft id must be 2-32 characters: a-z, 0-9 or '-', starting with a letter or digit")
    callsign = validate_callsign(callsign)
    if await store.callsign_taken(callsign, aircraft_id):
        raise ValueError(f"callsign {callsign} already belongs to another aircraft")
    existing = await store.get_aircraft(aircraft_id)
    if existing is not None and existing["kind"] == "demo":
        raise ValueError(f"{aircraft_id} is a demo aircraft of the simulator")
    code = pairing.new_code()
    code_hash, salt = await asyncio.to_thread(pairing.make_hash, code)
    token = new_device_token()
    await store.register_unit(aircraft_id, callsign, code_hash, salt, token_digest(token))
    url = pairing_url(site, aircraft_id, code)
    return {
        "aircraft_id": aircraft_id,
        "callsign": callsign,
        "code": code,
        "token": token,
        "url": url,
        "label_files": write_label(url, aircraft_id, out_dir, callsign),
    }


def _site(a: argparse.Namespace) -> str:
    site = a.site or os.environ.get("AEROLINK_SITE", "")
    if not site:
        raise SystemExit("error: give --site https://<host> or set AEROLINK_SITE (it goes into the QR code)")
    return site


async def _main(a: argparse.Namespace) -> None:
    store = Store.connect(Settings.from_env().database_url)
    try:
        if a.cmd == "provision":
            try:
                r = await provision(store, a.aircraft_id, a.callsign, _site(a), a.out_dir)
            except ValueError as e:
                raise SystemExit(f"error: {e}") from e
            print(f"registered {a.aircraft_id} ({r['callsign']}) as a unit")
            print(f"pairing code (shown once): {r['code']}")
            print(f"pairing link: {r['url']}")
            print(f"device token (shown once): {r['token']}")
            print("QR label: " + ", ".join(str(p) for p in r["label_files"]) + "  (contains the code; keep private)")
        elif a.cmd == "rotate":
            row = await store.get_aircraft(a.aircraft_id)
            if row is None:
                raise SystemExit(f"error: {a.aircraft_id} is not registered")
            code = await set_new_code(store, a.aircraft_id)
            assert code is not None
            url = pairing_url(_site(a), a.aircraft_id, code)
            print(f"new pairing code for {a.aircraft_id}; every paired screen was signed out")
            print(f"pairing code (shown once): {code}")
            print(f"pairing link: {url}")
            files = write_label(url, a.aircraft_id, a.out_dir, row["callsign"])
            print("QR label: " + ", ".join(str(p) for p in files) + "  (contains the code; keep private)")
        elif a.cmd == "rotate-token":
            token = new_device_token()
            if not await store.set_token_hash(a.aircraft_id, token_digest(token)):
                raise SystemExit(f"error: {a.aircraft_id} is not registered")
            print(f"new device token for {a.aircraft_id} (shown once): {token}")
        else:
            for d in await store.list_aircraft():
                print(f"{d['id']:<16} {d['callsign']:<10} {d['kind']}")
    finally:
        await store.close()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    prov = sub.add_parser("provision", help="register a unit; print its pairing code and device token once")
    prov.add_argument("aircraft_id")
    prov.add_argument("--callsign", required=True, help="radio callsign, 2-10 characters A-Z 0-9 -, e.g. N123AL")
    rot = sub.add_parser("rotate", help="new pairing code; ends all screen sessions")
    rot.add_argument("aircraft_id")
    for p in (prov, rot):
        p.add_argument("--site", help="public site, e.g. https://aerolink.example (default: $AEROLINK_SITE)")
        p.add_argument("--out-dir", type=Path, default=DEFAULT_LABEL_DIR, help="where to write the QR label")
    rt = sub.add_parser("rotate-token", help="new device token for POST /api/telemetry")
    rt.add_argument("aircraft_id")
    sub.add_parser("list")
    asyncio.run(_main(ap.parse_args(argv)))


if __name__ == "__main__":
    main()
