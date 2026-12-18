"""Paired, deterministic offline fixtures. All labels, objects and forms are synthetic.

Tested with Pillow 12.3.0, NumPy 2.5.1 and FreeType 2.14.3. Text rendering
uses local DejaVu Sans regular/bold. Pin fonts and libraries for byte replay.
"""
from io import BytesIO


def _label(draw, center, text, size, ink="#263040", bold=True):
    from PIL import ImageFont

    font = ImageFont.truetype("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", size)
    draw.text(center, text, fill=ink, font=font, anchor="mm")


def _scan(image, draw, code):
    import numpy as np
    from PIL import Image, ImageFilter

    draw.rectangle((0, 0, 575, 575), fill="#f3f1ea")
    _label(draw, (286, 64), "DISPATCH NOTE", 37)
    draw.line((50, 105, 525, 105), fill="#373533", width=3)
    _label(draw, (167, 146), "DEPOT    NORTH", 20, bold=False)
    _label(draw, (425, 146), "LANE     D", 20, bold=False)
    _label(draw, (288, 204), "BAY", 40)
    for x in range(153, 424, 24):
        for y in (237, 410):
            draw.line((x, y, x + 12, y), fill="#404040", width=4)
    for y in range(237, 410, 25):
        for x in (153, 429):
            draw.line((x, y, x, y + 13), fill="#404040", width=4)
    _label(draw, (290, 319), code, 148, "#14141a")
    rng = np.random.default_rng(312)
    x = 58
    while x < 355:
        w = int(rng.integers(1, 7))
        draw.rectangle((x, 468, x + w, 516), fill="#1c1c24")
        x += w + int(rng.integers(2, 8))
    draw.ellipse((391, 429, 505, 543), outline="#765960", width=3)
    _label(draw, (448, 486), "SORT", 25, "#765960")
    sheet = image.rotate(-2.3, resample=Image.Resampling.BICUBIC, fillcolor="#d6d3cd")
    sheet = sheet.filter(ImageFilter.GaussianBlur(0.95))
    noise = rng.normal(0, 8, (576, 576)) + rng.normal(0, 2, (576, 1))
    noise -= 33 * np.exp(-np.arange(576) / 26)
    image.paste(Image.fromarray(np.clip(np.asarray(sheet) + noise[..., None], 0, 255).astype('uint8')))


def _document(image, draw, qty):
    navy, blue = "#173256", "#0a68aa"
    draw.rectangle((0, 0, 575, 575), fill="#fcfcfa")
    draw.rectangle((0, 0, 575, 100), fill=navy)
    _label(draw, (211, 50), "Parts list", 57, "white")
    _label(draw, (493, 52), "REV 03", 18, "#ace1ef")
    _label(draw, (138, 139), "Assembly kit   /   K-19", 17, bold=False)
    _label(draw, (476, 139), "Page 1 of 1", 16, bold=False)
    draw.rectangle((38, 178, 538, 229), fill=blue)
    _label(draw, (179, 201), "Item", 30, "white")
    _label(draw, (436, 201), "Qty", 30, "white")
    for i, (name, count) in enumerate((("Pins", "08"), ("Bolts", qty), ("Nuts", "32"))):
        y = 230 + i * 92
        draw.rectangle((38, y, 538, y + 91), fill=("#e1eff8", "#f7f9fa")[i % 2])
        draw.line((330, y, 330, y + 92), fill="#aac6db", width=2)
        _label(draw, (180, y + 43), name, 56, navy)
        _label(draw, (436, y + 43), count, 63, navy)
    _label(draw, (197, 537), "Count parts before assembly", 19, navy, False)


def _board(image, draw, ref):
    ink, mask, tin = "#f4f2dc", "#14594c", "#cbd2d0"
    draw.rectangle((0, 0, 575, 575), fill=mask)
    for i in range(14):
        x = i * 19 + 164
        for sign, origin in ((-1, 174), (1, 486)):
            y = origin + sign * (23 + 4 * (i % 4))
            end = (x + 23, y + sign * 23)
            draw.line([(x, origin), (x, y), end], fill="#277863", width=6)
            draw.ellipse((end[0]-5, end[1]-5, end[0]+5, end[1]+5),
                         fill="#0b2621", outline="#ac9355", width=2)
        for pin in [(x, 169, x+9, 215), (x, 443, x+9, 492),
                    (126, x+36, 172, x+45), (406, x+36, 452, x+45)]:
            draw.rectangle(pin, fill=tin, outline="#787d70", width=2)
    draw.rounded_rectangle((154, 193, 428, 468), 9, fill="#082723")
    draw.rounded_rectangle((150, 187, 424, 462), 9, fill="#25272a", outline="#494844", width=4)
    draw.ellipse((170, 207, 190, 227), fill="#0b1115")
    _label(draw, (287, 315), "MX-402", 34, "#979c9b")
    _label(draw, (287, 353), "QF  071", 20, "#979c9b", False)
    _label(draw, (288, 65), ref, 88, ink)
    for x in (62, 510):
        draw.ellipse((x-30, 26, x+30, 86), fill="#242727", outline="#d9b469", width=11)
        for i in range(6):
            y = 160 + i * 69
            _label(draw, (x, y-28), f"R{i+1+(x>300)*6}", 17, ink)
            draw.rounded_rectangle((x-38, y-14, x+38, y+14), 3, fill=tin, outline="#848885")
            draw.rectangle((x-24, y-15, x+24, y+15), fill="#141819")
            _label(draw, (x, y), "103", 14, "#d0d5c8", False)


def _photo(image, draw, color):
    """Orthographic still life with wood grain, cast shadows and a softbox reflection."""
    import numpy as np
    from PIL import Image, ImageFilter

    y, x = np.indices((576, 576), dtype=np.float32)
    rng = np.random.default_rng(707)
    grain = y + .07*x + 5*np.sin(x/90 + y/65) + rng.normal(0, .45, x.shape)
    light = 1.18 - (x+y)/2700 + .041*np.sin(grain*2.7) + .05*np.cos(grain*.25)
    light -= .24 * ((y + .07*x) % 147 < 2)
    table = light[..., None] * np.array([185, 140, 97])
    center = (201, 28, 33) if color == "RED" else (20, 72, 198)
    balls = [(120, 122, 72, (57, 118, 79)), (470, 159, 61, (220, 163, 34)),
             (292, 342, 156, center)]
    for cx, cy, radius, _ in balls:
        dx, dy = (x-cx)/radius, (y-cy)/radius
        shadow = np.exp(-((dx-.64)**2 + (dy-.62)**2)*1.5)
        contact = np.exp(-(dx**2 + (dy-.38)**2)*2)
        table *= (1 - .5*shadow - .42*contact)[..., None]
    for cx, cy, radius, albedo in balls:
        dx, dy = (x-cx)/radius, (y-cy)/radius
        r2 = dx*dx + dy*dy
        z = np.sqrt(np.maximum(0, 1-r2))
        diffuse = np.maximum(0, -.54*dx - .63*dy + .56*z)
        sheen = 180*np.clip(-.31*dx - .36*dy + .88*z, 0, 1)**85 + 55*(1-z)**3
        bounce = np.maximum(0, dy)**2 * (1-z)
        shade = (.27 + .89*diffuse)[..., None] * albedo
        shade += sheen[..., None] + bounce[..., None] * [80, 57, 38]
        table[r2 <= 1] = shade[r2 <= 1]
    frame = Image.fromarray(np.clip(table, 0, 255).astype('uint8'))
    focus = Image.fromarray(np.clip((230-y)*1.6, 0, 255).astype('uint8'))
    frame.paste(frame.filter(ImageFilter.GaussianBlur(4)), mask=focus)
    noise = rng.normal(0, 1.9, table.shape)
    image.paste(Image.fromarray(np.clip(np.asarray(frame) + noise, 0, 255).astype('uint8')))


def scenes(size=576):
    """Yield family, variant, RGB PNG, question and exact answer. No border or metadata."""
    from PIL import Image, ImageDraw

    if type(size) is not int or size not in (64, 576):
        raise ValueError("supported sizes are 64 and 576")
    cases = (
        ("scan", _scan, "Which two digits are inside the dashed rectangle?", ("27", "84")),
        ("board", _board, "What is the reference designator above the large square chip?", ("U3", "U7")),
        ("document", _document, "What quantity is listed for bolts?", ("14", "26")),
        ("photo", _photo, "What color is the largest ball?", ("RED", "BLUE")),
    )
    for family, render, question, answers in cases:
        for variant, answer in zip(("a", "b"), answers):
            image = Image.new("RGB", (576, 576))
            render(image, ImageDraw.Draw(image), answer)
            if size == 64:
                image = image.resize((64, 64), Image.Resampling.LANCZOS)
            with BytesIO() as data:
                image.save(data, format="PNG")
                yield family, variant, data.getvalue(), question + " Return one word or code.", answer
