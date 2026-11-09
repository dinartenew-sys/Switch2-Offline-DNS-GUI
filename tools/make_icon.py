"""Modern app icon: gradient squircle tile with a gradient Ethernet port glyph."""
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

out_dir = Path(sys.argv[1])
S = 1024


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def gradient(size, top_left, bottom_right):
    """Diagonal gradient image from top-left colour to bottom-right colour."""
    w, h = size
    g = Image.new("RGBA", size)
    px = g.load()
    for y in range(h):
        for x in range(w):
            px[x, y] = lerp(top_left, bottom_right, (x / w + y / h) / 2)
    return g


def gradient_fast(size, c0, c1):
    small = gradient((64, 64), c0, c1)
    return small.resize(size, Image.BICUBIC)


def squircle_mask(size, inset, radius):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle((inset, inset, size - inset, size - inset), radius=radius, fill=255)
    return m


canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))

# Soft drop shadow under the tile
shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(shadow).rounded_rectangle((70, 96, S - 70, S - 40), radius=240, fill=(0, 0, 0, 120))
canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(28)))

# Tile: deep navy gradient
tile_mask = squircle_mask(S, 56, 250)
tile = gradient_fast((S, S), (34, 52, 74, 255), (10, 16, 26, 255))
canvas.paste(tile, (0, 0), tile_mask)

# Very soft light from the top - no hard-edged gloss band
sheen = Image.new("L", (S, S), 0)
ImageDraw.Draw(sheen).ellipse((-100, -620, S + 100, 380), fill=22)
sheen = ImageChops.multiply(sheen.filter(ImageFilter.GaussianBlur(120)), tile_mask)
canvas.alpha_composite(Image.merge("RGBA", (*[Image.new("L", (S, S), 255)] * 3, sheen)))

# Hairline inner border
border = Image.new("L", (S, S), 0)
bd = ImageDraw.Draw(border)
bd.rounded_rectangle((56, 56, S - 56, S - 56), radius=250, outline=70, width=6)
canvas.alpha_composite(Image.merge("RGBA", (*[Image.new("L", (S, S), 255)] * 3, border)))

# Port glyph mask: rounded housing minus the socket cavity (pins left solid)
glyph = Image.new("L", (S, S), 0)
g = ImageDraw.Draw(glyph)
g.rounded_rectangle((246, 262, 778, 778), radius=96, fill=255)
cavity = [(326, 352, 698, 610), (424, 580, 600, 690)]
g.rounded_rectangle(cavity[0], radius=40, fill=0)
g.rounded_rectangle(cavity[1], radius=26, fill=0)
g.rectangle((424, 580, 600, 640), fill=0)
# Four bold contacts (reads cleanly at 16-32 px, unlike eight thin ones)
pin_w, gap = 50, 34
x = (S - (4 * pin_w + 3 * gap)) // 2
for _ in range(4):
    g.rounded_rectangle((x, 378, x + pin_w, 500), radius=18, fill=255)
    x += pin_w + gap

# Glow behind the glyph
glow = Image.merge("RGBA", (
    Image.new("L", (S, S), 64), Image.new("L", (S, S), 230), Image.new("L", (S, S), 205),
    glyph.filter(ImageFilter.GaussianBlur(40)).point(lambda v: v * 0.55),
))
canvas.alpha_composite(glow)

# Glyph fill: teal -> cyan gradient
fill = gradient_fast((S, S), (126, 240, 214, 255), (40, 190, 220, 255))
glyph_layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
glyph_layer.paste(fill, (0, 0), glyph)
canvas.alpha_composite(glyph_layer)

sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
canvas.resize((256, 256), Image.LANCZOS).save(out_dir / "app_icon.ico", sizes=[(s, s) for s in sizes])
canvas.resize((512, 512), Image.LANCZOS).save(out_dir / "app_icon_v2_preview.png")

for name, bg in (("light", (243, 243, 243, 255)), ("dark", (32, 32, 32, 255))):
    strip = Image.new("RGBA", (16 + 24 + 32 + 48 + 64 + 6 * 12, 76), bg)
    x = 12
    for s in (16, 24, 32, 48, 64):
        strip.alpha_composite(canvas.resize((s, s), Image.LANCZOS), (x, 76 - s - 6))
        x += s + 12
    strip.resize((strip.width * 3, strip.height * 3), Image.NEAREST).save(out_dir / f"app_icon_v2_small_{name}.png")
print("icon v2 written")
