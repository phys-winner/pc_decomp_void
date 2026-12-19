"""The renderer's pixel interpolator packing (RendererD3D 0x1619B240, 0x1619AEC0).

A generated effect is compiled three times: a preliminary ps_3_0 with every
interpolator in a register of its own (flags 0x4412), then, once its bytecode
tells which of them are read, the packed ps_3_0 (0x8410) and, when that fails,
the packed ps_2_0 (0x8010). A packed text is a pure function of the preliminary
text and of the registers that its bytecode declares.
"""
import re
import struct

FINALS = (("ps_3_0", 0x8410, 10), ("ps_2_0", 0x8010, 8))
PRELIMINARY = ("ps_3_0", 0x4412)
_TAIL = "#ifdef profile_ps_3_0\nhalf VFace : VFACE;\n#endif\n};"
_DEFINE = re.compile(r"#define Interpolator([1-4])D(\d+) inp\.Interp(\d+)\.\w+\n")
_COLOR = re.compile(r"#define ColorInterpolator(\d+) inp\.Color(\d+)\.xyz\n")
COLOR = 0       # the "components" of a vertex colour: it keeps a COLOR register of its own


def semantic(register):
    return f"TEXCOORD{register}" if register < 16 else f"COLOR{register - 14}"


def preliminary_header(counts):
    """counts: {components: number of interpolators}."""
    sizes, defines = [], {}
    for size in (4, 3, 2, 1):
        for index in range(counts.get(size, 0)):
            defines[size, index] = f"inp.Interp{len(sizes)}." + "xyzw"[:size]
            sizes.append(3 if size == 1 else size)
    return _header(sizes, defines, counts)


def _header(sizes, defines, counts):
    lines = ["struct PS_INPUT {"]
    colors = [index for size, index in sorted(defines) if size == COLOR]
    lines += [f"half3 Color{n}: COLOR{n};" for n in range(len(colors))]
    lines += [f"half{size} Interp{n}: {semantic(n)};" for n, size in enumerate(sizes)]
    for size in (COLOR, 1, 2, 3, 4):
        for index in range(counts.get(size, 0)):
            name = f"Interpolator{size}D{index}" if size else f"ColorInterpolator{index}"
            value = defines.get((size, index))
            lines.append(f"#define {name} {value or 0}")
            if value is None:
                switch = f"INTERPOLATOR{size}D" if size else "COLOR_INTERPOLATOR"    # 0x161F3460
                lines.append(f"#define DISABLE_{switch}{index} 1")
    return "\n".join(lines) + "\n" + _TAIL


def packed_header(counts, used, profile):
    """used: the (components, index) pairs that the preliminary bytecode reads."""
    limit = {name: registers for name, _, registers in FINALS}[profile]
    used = sorted(used)
    colors = [item for item in used if item[0] == COLOR]
    if profile == "ps_3_0":
        limit -= len(colors)
    sizes, places = [], {}           # places: interpolator -> [(register, first, count)]

    def place(item, size):
        places[item] = [(len(sizes), 0, item[0])]
        sizes.append(size)

    for size in (4, 3):
        for item in used:
            if item[0] == size:
                place(item, size)
    pairs = [item for item in used if item[0] == 2]
    if profile == "ps_3_0" or len(used) > 4:
        while len(pairs) > 1:
            first, second = pairs.pop(0), pairs.pop(0)
            place(first, 4)
            places[second] = [(len(sizes) - 1, 2, 2)]
    for item in pairs:
        place(item, 2)
    for item in used:
        if item[0] == 1:
            free = [n for n, size in enumerate(sizes) if size == 3] or \
                   [n for n, size in enumerate(sizes) if size < 4]
            if free:
                places[item] = [(free[0], sizes[free[0]], 1)]
                sizes[free[0]] += 1
            else:
                place(item, 3)

    def spread(width, hosts_needed):
        """Split a register of its own over the free w of later 3D registers."""
        own = [item for item in used if item[0] == width and len(places[item]) == 1
               and sizes[places[item][0][0]] == width]
        if not own:
            return False
        item = own[0]
        hosts = [other for other in used if other[0] == 3 and len(places[other]) == 1
                 and sizes[places[other][0][0]] == 3 and (width != 3 or other > item)][:hosts_needed]
        if len(hosts) < hosts_needed:
            return False
        gone = places[item][0][0]
        parts = []
        for host in hosts:
            register = places[host][0][0]
            sizes[register] = 4
            parts.append((register, 3, 1))
        places[item] = parts
        del sizes[gone]
        for key, value in places.items():
            places[key] = [(r - (r > gone), first, count) for r, first, count in value]
        return True

    if len(sizes) > limit:
        spread(2, 2)
    while len(sizes) > limit and spread(3, 3):
        pass

    def text(item):
        parts = [f"inp.Interp{r}." + ("wz" if (first, count) == (2, 2) else "xyzw"[first:first + count])
                 for r, first, count in places[item]]
        return parts[0] if len(parts) == 1 else f"half{item[0]}(" + ", ".join(parts) + ")"
    defines = {item: text(item) for item in used if item[0] != COLOR}
    defines.update({item: f"inp.Color{n}.xyz" for n, item in enumerate(colors)})
    return _header(sizes, defines, counts)


def used_interpolators(source, bytecode):
    """The interpolators whose registers the preliminary bytecode declares."""
    declared = set()
    words = struct.unpack(f"<{len(bytecode) // 4}I", bytecode)
    n = 1
    while n < len(words) and words[n] != 0xFFFF:
        token = words[n]
        if token & 0xFFFF == 0xFFFE:
            n += 1 + (token >> 16 & 0x7FFF)
            continue
        if token & 0xFFFF == 0x1F and words[n + 2] >> 28 & 7 == 1:
            declared.add((words[n + 1] & 31, words[n + 1] >> 16 & 15))
        n += 1 + (token >> 24 & 15)
    used = set()
    for size, index, register in _DEFINE.findall(source[:source.index(_TAIL)]):
        register = int(register)
        if ((5, register) if register < 16 else (10, register - 14)) in declared:
            used.add((int(size), int(index)))
    for index, register in _COLOR.findall(source[:source.index(_TAIL)]):
        if (10, int(register)) in declared:
            used.add((COLOR, int(index)))
    return used


def final_source(source, used, profile):
    end = source.index(_TAIL)
    counts = {}
    for size, _, _ in _DEFINE.findall(source[:end]):
        counts[int(size)] = counts.get(int(size), 0) + 1
    counts[COLOR] = len(_COLOR.findall(source[:end]))
    return packed_header(counts, used, profile) + source[end + len(_TAIL):]
