# -*- coding: utf-8 -*-
"""
Icon generator for the "jamesjp thailand - 3D Offset" Fusion 360 add-in.

Draws a primary 3D curve plus an offset copy of it, with small arrows showing
the offset direction.  Rendered at high resolution and down-sampled so the line
art is smooth at 16 / 32 / 64 px.

Run:  python make_icons.py
Output: 3d_offset/16x16.png, 3d_offset/32x32.png, 3d_offset/64x64.png
"""

import math
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.realpath(__file__))
OUT_DIR = os.path.join(HERE, '3d_offset')

# Palette (RGBA). Transparent background so the icon sits on any toolbar theme.
PRIMARY = (54, 132, 214, 255)    # blue   - the selected curve
OFFSET = (240, 152, 46, 255)     # amber  - the offset copy
ARROW = (170, 174, 184, 255)     # grey   - offset direction hints

SS = 8  # supersampling factor for anti-aliasing


def primary_point(t):
    """Normalised (x, y) along the primary curve, y measured downward."""
    x = 0.15 + 0.64 * t
    y = 0.74 - 0.42 * t + 0.10 * math.sin(t * math.pi)
    return x, y


# Constant offset (in normalised space) that clearly separates the two curves.
OFF_DX, OFF_DY = 0.13, -0.30


def offset_point(t):
    x, y = primary_point(t)
    return x + OFF_DX, y + OFF_DY


def _poly(fn, n, w, h):
    return [(fn(i / (n - 1))[0] * w, fn(i / (n - 1))[1] * h) for i in range(n)]


def _thick_line(draw, pts, color, width):
    draw.line(pts, fill=color, width=width, joint='curve')
    # Round the end caps.
    r = width / 2
    for (x, y) in (pts[0], pts[-1]):
        draw.ellipse([x - r, y - r, x + r, y + r], fill=color)


def _arrow(draw, p_from, p_to, color, width):
    draw.line([p_from, p_to], fill=color, width=width)
    # Arrow head at p_to.
    ang = math.atan2(p_to[1] - p_from[1], p_to[0] - p_from[0])
    head = width * 3.0
    for da in (math.radians(150), math.radians(-150)):
        hx = p_to[0] + head * math.cos(ang + da)
        hy = p_to[1] + head * math.sin(ang + da)
        draw.line([p_to, (hx, hy)], fill=color, width=width)


def render(size):
    w = h = size * SS
    img = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    n = 60
    primary = _poly(primary_point, n, w, h)
    offset = _poly(offset_point, n, w, h)

    line_w = max(2, int(round(size * SS * 0.075)))
    arrow_w = max(1, int(round(size * SS * 0.050)))

    # Direction arrows first so the curves sit on top of their tails.
    for t in (0.28, 0.72):
        pf = (primary_point(t)[0] * w, primary_point(t)[1] * h)
        pt = (offset_point(t)[0] * w, offset_point(t)[1] * h)
        _arrow(draw, pf, pt, ARROW, arrow_w)

    _thick_line(draw, primary, PRIMARY, line_w)
    _thick_line(draw, offset, OFFSET, line_w)

    return img.resize((size, size), Image.LANCZOS)


def _hex(rgba):
    return '#{:02x}{:02x}{:02x}'.format(rgba[0], rgba[1], rgba[2])


def _points_attr(fn, n, scale):
    return ' '.join(
        '{:.2f},{:.2f}'.format(fn(i / (n - 1))[0] * scale, fn(i / (n - 1))[1] * scale)
        for i in range(n)
    )


def write_svg():
    """
    Emit a vector version of the icon (AddInIcon.svg) in the add-in root folder.
    Fusion shows this in the Scripts and Add-Ins dialog (manifest iconFilename).
    """
    S = 64
    n = 40
    lw = S * 0.075
    aw = S * 0.05

    arrow_segs = []
    for t in (0.28, 0.72):
        fx, fy = primary_point(t)
        tx, ty = offset_point(t)
        fx, fy, tx, ty = fx * S, fy * S, tx * S, ty * S
        ang = math.atan2(ty - fy, tx - fx)
        head = aw * 3.0
        h1 = (tx + head * math.cos(ang + math.radians(150)),
              ty + head * math.sin(ang + math.radians(150)))
        h2 = (tx + head * math.cos(ang - math.radians(150)),
              ty + head * math.sin(ang - math.radians(150)))
        arrow_segs.append(
            '<line x1="{:.2f}" y1="{:.2f}" x2="{:.2f}" y2="{:.2f}"/>'.format(fx, fy, tx, ty))
        arrow_segs.append(
            '<line x1="{:.2f}" y1="{:.2f}" x2="{:.2f}" y2="{:.2f}"/>'.format(tx, ty, *h1))
        arrow_segs.append(
            '<line x1="{:.2f}" y1="{:.2f}" x2="{:.2f}" y2="{:.2f}"/>'.format(tx, ty, *h2))

    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" '
        'viewBox="0 0 64 64">\n'
        '  <g fill="none" stroke-linecap="round" stroke-linejoin="round">\n'
        '    <g stroke="{arrow}" stroke-width="{aw:.2f}">\n      {arrows}\n    </g>\n'
        '    <polyline points="{prim}" stroke="{pcol}" stroke-width="{lw:.2f}"/>\n'
        '    <polyline points="{offs}" stroke="{ocol}" stroke-width="{lw:.2f}"/>\n'
        '  </g>\n'
        '</svg>\n'
    ).format(
        arrow=_hex(ARROW), aw=aw, arrows='\n      '.join(arrow_segs),
        prim=_points_attr(primary_point, n, 64), pcol=_hex(PRIMARY),
        offs=_points_attr(offset_point, n, 64), ocol=_hex(OFFSET),
        lw=lw,
    )
    out = os.path.join(os.path.dirname(HERE), 'AddInIcon.svg')
    with open(out, 'w', encoding='utf-8') as f:
        f.write(svg)
    print('wrote', out)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    for size in (16, 32, 64):
        img = render(size)
        path = os.path.join(OUT_DIR, '{0}x{0}.png'.format(size))
        img.save(path)
        print('wrote', path)
    write_svg()


if __name__ == '__main__':
    main()
