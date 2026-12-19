"""The port's label font (portfont_<px>.ft) is the Russian release's: in it the
codes U+00C0..U+00FF are drawn as the Cyrillic letters of code page 1251, so
German and Polish labels came out as "Tastengr[ts][Ya]e". western_letters()
redraws the codes those two languages use from the font's own letters and the
accents of its Cyrillic ones; the sharp s comes from the German release.

.ft: u32 line height, u32 cell height, u32 glyph count, glyphs of 18 bytes
(u16 code, u32 width, u32 0, u32 0, u32 advance) by falling width, four zero
bytes, then every glyph's width * cell height coverage bytes, bottom row first."""
import struct

# accented letter: (its base, a Cyrillic letter with the accent, the same without)
COMPOSED = {
    "ä": ("a", "ё", "е"), "ö": ("o", "ё", "е"), "ü": ("u", "ё", "е"),
    "Ä": ("A", "Ё", "Е"), "Ö": ("O", "Ё", "Е"), "Ü": ("U", "Ё", "Е"),
    "ó": ("o", "ѓ", "г"), "Ó": ("O", "Ѓ", "Г"),
}


def parse(data):
    """(line height, cell height, {code: [width, 0, 0, advance, rows]}) in file order."""
    line, cell, count = struct.unpack_from("<3I", data)
    at = 12 + 18 * count
    assert data[at:at + 4] == bytes(4)
    at += 4
    glyphs = {}
    for i in range(count):
        code, width, a, b, advance = struct.unpack_from("<H4I", data, 12 + 18 * i)
        assert code not in glyphs
        glyphs[code] = [width, a, b, advance, [data[at + y * width:at + (y + 1) * width] for y in range(cell)]]
        at += width * cell
    assert at == len(data)
    return line, cell, glyphs


def build(line, cell, glyphs):
    return (struct.pack("<3I", line, cell, len(glyphs))
            + b"".join(struct.pack("<H4I", code, *g[:4]) for code, g in glyphs.items()) + bytes(4)
            + b"".join(row for g in glyphs.values() for row in g[4]))


def ink(rows, low=0):
    """(left, right, bottom, top) of the drawn pixels from row low up."""
    ys = [y for y, row in enumerate(rows) if y >= low and max(row, default=0) > 40]
    xs = [x for y in ys for x, v in enumerate(rows[y]) if v > 40]
    return min(xs), max(xs), min(ys), max(ys)


def composed(glyphs, base, accented, plain):
    width, a, b, advance, rows = glyphs[ord(base)]
    top = ink(glyphs[ord(plain)][4])[3]
    marked = glyphs[ord(accented)][4]
    start = top + 1                    # what stands above the plain letter is the accent
    left, right, _, highest = ink(marked, start)
    body = ink(rows)
    shift = round((body[0] + body[1] - left - right) / 2)
    out = [bytearray(row) for row in rows]
    lift = max(0, min(body[3] - top, len(marked) - 1 - highest))
    for y in range(start, len(marked)):
        for x, v in enumerate(marked[y]):
            if v and y + lift < len(out) and 0 <= x + shift < width:
                out[y + lift][x + shift] = max(v, out[y + lift][x + shift])
    return [width, a, b, advance, [bytes(row) for row in out]]


def western_letters(data, german):
    """data with the German and Polish letters of Latin-1 drawn as such.
    german: the German release's fonts (any sizes); the one whose capitals
    are nearest in height gives the sharp s."""
    line, cell, glyphs = parse(data)
    assert build(line, cell, glyphs) == data
    new = {ord(c): composed(glyphs, *how) for c, how in COMPOSED.items()}
    bottom, top = ink(glyphs[ord("H")][4])[2:]

    def capital(font):
        low, high = ink(font[2][ord("H")][4])[2:]
        return abs((high - low) - (top - bottom))
    font = min((parse(g) for g in german), key=capital)
    width, a, b, advance, rows = font[2][ord("ß")]
    down = ink(font[2][ord("H")][4])[2] - bottom      # its baseline onto ours
    new[ord("ß")] = [width, a, b, advance,
                     [rows[y + down] if 0 <= y + down < len(rows) else bytes(width) for y in range(cell)]]
    glyphs.update(new)
    order = sorted(glyphs, key=lambda code: -glyphs[code][0])     # stable: the file's order by width
    return build(line, cell, {code: glyphs[code] for code in order})
