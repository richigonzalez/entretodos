"""Render the PNG images used in emails (most mail clients don't show SVG).

The candle states mirror the veladora in templates/funerals/partials/veladora.html and
its CSS colors. Run after changing the design:

    python scripts/build_email_assets.py
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "funerals" / "static" / "funerals" / "email"
SCALE = 3  # rendered at 3x for sharp images on high-density screens

GLASS = (
    '<rect x="5" y="36" width="30" height="46" rx="6" fill="#F6EEE4" fill-opacity="0.07"'
    ' stroke="#F6EEE4" stroke-opacity="0.42" stroke-width="1.2"/>'
)
SHINE = '<rect x="10.5" y="43" width="2.6" height="32" rx="1.3" fill="#FFFFFF" fill-opacity="0.2"/>'
FLAME = (
    '<path d="M20 3C27.5 14.5 28.5 23 20 31.5 11.5 23 12.5 14.5 20 3Z" fill="#F2A93B"/>'
    '<path d="M20 15c3.6 5.4 3.6 10.6 0 15.2-3.6-4.6-3.6-9.8 0-15.2Z" fill="#FFE3AE"/>'
)
GLOW = (
    '<defs><radialGradient id="g" cx="50%" cy="50%" r="50%">'
    '<stop offset="0" stop-color="#F2A93B" stop-opacity="{opacity}"/>'
    '<stop offset="1" stop-color="#F2A93B" stop-opacity="0"/></radialGradient></defs>'
    '<ellipse cx="20" cy="{cy}" rx="{r}" ry="{r}" fill="url(#g)"/>'
)


def candle(state: str) -> str:
    lit = state in {"lit", "kindling"}
    wax = "#F6EEE4" if lit else "#5D4B68"
    wick = "#2A1E2F" if lit else "#A796B2"
    parts = []
    if state == "lit":
        parts.append(GLOW.format(opacity=0.55, cy=20, r=19))
    elif state == "kindling":
        parts.append(GLOW.format(opacity=0.4, cy=26, r=11))
    elif state == "waiting":
        parts.append(GLOW.format(opacity=0.45, cy=32, r=7))
    if state == "lit":
        parts.append(FLAME)
    elif state == "kindling":
        parts.append(f'<g transform="translate(20 31.5) scale(0.55) translate(-20 -31.5)">{FLAME}</g>')
    elif state == "waiting":
        parts.append('<circle cx="20" cy="32" r="2.2" fill="#FF7B2E"/>')
    parts.append(f'<path d="M20 31.5v5" stroke="{wick}" stroke-width="1.6" stroke-linecap="round" fill="none"/>')
    parts.append(GLASS)
    parts.append(f'<rect x="8.5" y="41" width="23" height="37.5" rx="3.5" fill="{wax}"/>')
    parts.append(SHINE)
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 84" width="40" height="84">{"".join(parts)}</svg>'


MARK = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="32" height="32">'
    '<rect width="32" height="32" rx="8" fill="#241929"/>'
    '<path d="M16 4c5 7.6 5.7 13.3 0 18.8C10.3 17.3 11 11.6 16 4Z" fill="#F2A93B"/>'
    '<path d="M16 11.5c2.4 3.6 2.4 7 0 10-2.4-3-2.4-6.4 0-10Z" fill="#FFE3AE"/>'
    '<rect x="11" y="23" width="10" height="6" rx="1.5" fill="#F6EEE4"/></svg>'
)


def render(svg: str, name: str, width: int) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".svg", delete=False) as tmp:
        tmp.write(svg)
    subprocess.run(  # noqa: S603 - fixed tool and paths
        ["rsvg-convert", "-w", str(width * SCALE), "-o", str(OUT / name), tmp.name],  # noqa: S607
        check=True,
    )
    Path(tmp.name).unlink()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for state in ("lit", "kindling", "waiting", "unlit"):
        render(candle(state), f"vela-{state}.png", 34)
    render(MARK, "marca.png", 28)
    print(f"Wrote email images to {OUT}")


if __name__ == "__main__":
    main()
