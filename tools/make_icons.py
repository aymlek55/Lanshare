"""Draws every icon the apps need, so there are no binary assets to keep in source.

    python make_icons.py windows   -> windows/lanshare_ui/icons.py and windows/lanshare.ico
    python make_icons.py android   -> android/res/... launcher and notification icons
"""

import base64
import io
import os
import sys

from PIL import Image, ImageDraw

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SUPER = 8
ACCENT = "#2F6BFF"


def render(width, height, scale, paint):
    """Paint in 'unit' coordinates (1 unit = 1 pixel at 1x) with anti-aliasing."""
    w, h = round(width * scale), round(height * scale)
    big = Image.new("RGBA", (w * SUPER, h * SUPER), (0, 0, 0, 0))
    paint(ImageDraw.Draw(big), SUPER * scale)
    return big.resize((w, h), Image.LANCZOS)


def box(k, x1, y1, x2, y2):
    return [x1 * k, y1 * k, x2 * k, y2 * k]


def paint_folder(d, k, ox=0.0, oy=0.0):
    d.rounded_rectangle(box(k, ox + 1, oy + 3, ox + 9.5, oy + 8), radius=1.6 * k, fill="#E3A12A")
    d.rounded_rectangle(box(k, ox + 1, oy + 5, ox + 19, oy + 17.5), radius=2.2 * k, fill="#F7C04A")


def paint_file(d, k, ox=0.0, oy=0.0):
    d.rounded_rectangle(box(k, ox + 4, oy + 1, ox + 16, oy + 19), radius=1.6 * k,
                        fill="#FFFFFF", outline="#98A6BD", width=max(1, round(1.2 * k)))
    d.polygon([((ox + 11.5) * k, (oy + 1) * k), ((ox + 16) * k, (oy + 5.5) * k),
               ((ox + 11.5) * k, (oy + 5.5) * k)], fill="#D5DDEB")
    for y in (10, 13, 16):
        d.line([((ox + 7) * k, (oy + y) * k), ((ox + 13) * k, (oy + y) * k)],
               fill="#B8C3D6", width=max(1, round(1.1 * k)))


def paint_check(d, k, ox, oy, on):
    if on:
        d.rounded_rectangle(box(k, ox + 0.5, oy + 0.5, ox + 15.5, oy + 15.5), radius=3.2 * k, fill=ACCENT)
        d.line([((ox + 4) * k, (oy + 8.4) * k), ((ox + 6.9) * k, (oy + 11.3) * k), ((ox + 12) * k, (oy + 4.8) * k)],
               fill="#FFFFFF", width=round(1.9 * k), joint="curve")
    else:
        d.rounded_rectangle(box(k, ox + 0.9, oy + 0.9, ox + 15.1, oy + 15.1), radius=3 * k,
                            fill="#FFFFFF", outline="#A3AFC2", width=max(1, round(1.4 * k)))


def paint_remove(d, k):
    for a, b in (((6, 6), (14, 14)), ((14, 6), (6, 14))):
        d.line([(a[0] * k, a[1] * k), (b[0] * k, b[1] * k)], fill="#8C97A8", width=round(1.8 * k))


def paint_arrows(d, k, color="#FFFFFF", size=1024):
    """Two arrows, one up and one down: files going both ways."""
    u = size * k / 1024  # shapes below are drawn on a 1024-unit canvas
    up = [(356, 214), (236, 360), (324, 360), (324, 800), (388, 800), (388, 360), (476, 360)]
    down = [(668, 810), (788, 664), (700, 664), (700, 224), (636, 224), (636, 664), (548, 664)]
    for shape in (up, down):
        d.polygon([(x * u, y * u) for x, y in shape], fill=color)
        d.line([(x * u, y * u) for x, y in shape + shape[:1]], fill=color, width=max(1, round(30 * u)), joint="curve")


def app_icon(size, rounded=True):
    def paint(d, k):
        if rounded:
            grad = Image.new("RGBA", (round(size * SUPER), round(size * SUPER)))
            top, bottom = (84, 142, 255), (36, 82, 232)
            px = grad.load()
            n = grad.size[0]
            for y in range(n):
                for x in range(n):
                    t = (x + y) / (2 * n)
                    px[x, y] = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,)
            mask = Image.new("L", grad.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, n - 1, n - 1], radius=n * 0.225, fill=255)
            d._image.paste(grad, (0, 0), mask)
        paint_arrows(d, k, size=size)
    return render(size, size, 1, paint)


def glyph_only(size, inset=0.0):
    """White arrows on transparent, for notification and adaptive-icon foregrounds."""
    def paint(d, k):
        paint_arrows(d, k, size=size)
    return render(size, size, 1, paint)


def encode(img):
    buffer = io.BytesIO()
    img.save(buffer, "PNG", optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def windows():
    out = {}
    for scale, tag in ((1, "1"), (2, "2")):
        def one(paint_fn):
            return render(20, 20, scale, lambda d, k: paint_fn(d, k))

        def with_check(paint_fn, on):
            def paint(d, k):
                paint_check(d, k, 0, 2, on)
                paint_fn(d, k, 24, 0)
            return render(44, 20, scale, paint)

        out["folder@" + tag] = one(paint_folder)
        out["file@" + tag] = one(paint_file)
        out["folder_off@" + tag] = with_check(paint_folder, False)
        out["folder_on@" + tag] = with_check(paint_folder, True)
        out["file_off@" + tag] = with_check(paint_file, False)
        out["file_on@" + tag] = with_check(paint_file, True)
        out["remove@" + tag] = render(20, 20, scale, paint_remove)
        out["logo@" + tag] = app_icon(32 * scale)
    out["app"] = app_icon(96)

    target = os.path.join(ROOT, "windows", "lanshare_ui")
    os.makedirs(target, exist_ok=True)
    with open(os.path.join(target, "icons.py"), "w", encoding="utf-8") as handle:
        handle.write('"""Generated by tools/make_icons.py. Do not edit."""\n\nPNG = {\n')
        for name, image in sorted(out.items()):
            handle.write(f'    "{name}": (\n')
            data = encode(image)
            for i in range(0, len(data), 96):
                handle.write(f'        "{data[i:i + 96]}"\n')
            handle.write("    ),\n")
        handle.write("}\n")
    big = app_icon(256)
    big.save(os.path.join(ROOT, "windows", "lanshare.ico"),
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("windows icons written")


def android():
    res = os.path.join(ROOT, "android", "res")
    for folder in ("mipmap-anydpi-v26", "drawable-nodpi", "mipmap-nodpi"):
        os.makedirs(os.path.join(res, folder), exist_ok=True)
    app_icon(192).save(os.path.join(res, "mipmap-nodpi", "ic_launcher.png"))
    foreground = Image.new("RGBA", (432, 432), (0, 0, 0, 0))
    foreground.paste(glyph_only(256), (88, 88))  # keeps the glyph inside the 66% safe zone
    foreground.save(os.path.join(res, "drawable-nodpi", "ic_launcher_fg.png"))
    glyph_only(96).save(os.path.join(res, "drawable-nodpi", "ic_stat.png"))
    print("android icons written")


if __name__ == "__main__":
    {"windows": windows, "android": android}[sys.argv[1]]()
