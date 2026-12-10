"""Draw the brand icon (original artwork, not Green Hero's logo).

    python tools/make_icon.py custom_components/greenhero/brand
"""
import sys
from PIL import Image, ImageDraw, ImageChops

out_dir = sys.argv[1]
S = 2048  # supersampled canvas

def shield_mask(inset=0):
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    top, left, right = 70 + inset, 190 + inset, S - 190 - inset
    mid = S // 2
    pts = []
    # top edge with gentle dip, sides curving to a point at bottom
    import math
    pts += [(left, top + 120), (mid - 330, top + 40), (mid, top), (mid + 330, top + 40), (right, top + 120)]
    bottom = S - 70 - inset
    for i in range(41):  # right side curve
        t = i / 40
        x = right - (right - mid) * (t ** 2.2)
        y = top + 120 + (bottom - top - 120) * (math.sin(t * math.pi / 2))
        pts.append((x, y))
    for i in range(40, -1, -1):  # left side curve
        t = i / 40
        x = left + (mid - left) * (t ** 2.2)
        y = top + 120 + (bottom - top - 120) * (math.sin(t * math.pi / 2))
        pts.append((x, y))
    d.polygon(pts, fill=255)
    return m

# vertical green gradient
grad = Image.new("RGBA", (S, S))
gd = ImageDraw.Draw(grad)
c1, c2 = (76, 199, 103), (22, 120, 72)
for y in range(S):
    t = y / S
    gd.line([(0, y), (S, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(c1, c2)) + (255,))

img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
outer = shield_mask()
img.paste((14, 90, 55, 255), (0, 0), outer)            # dark rim
img.paste(grad, (0, 0), shield_mask(inset=60))        # gradient body

d = ImageDraw.Draw(img)
# leaf (lower left): lens = intersection of two circles, with a vein
R = 420
c1x, c1y, c2x, c2y = 837, 1299, 443, 931
a = Image.new("L", (S, S), 0); ImageDraw.Draw(a).ellipse((c1x-R, c1y-R, c1x+R, c1y+R), fill=255)
b = Image.new("L", (S, S), 0); ImageDraw.Draw(b).ellipse((c2x-R, c2y-R, c2x+R, c2y+R), fill=255)
leaf = ImageChops.multiply(a, b)
img.paste((205, 245, 195, 255), (0, 0), leaf)
d.line([(440, 1335), (840, 900)], fill=(40, 150, 85, 255), width=26)
# lightning bolt
bolt = [(1290, 360), (880, 1100), (1130, 1100), (980, 1720), (1480, 860), (1210, 860), (1400, 360)]
d.polygon(bolt, fill=(255, 255, 255, 255))

for size, name in ((256, "icon.png"), (512, "icon@2x.png")):
    im = img.resize((size, size), Image.LANCZOS)
    im.save(f"{out_dir}/{name}", optimize=True)
print("ok")
