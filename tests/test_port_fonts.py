"""The port's label font shows German and Polish letters and leaves the rest alone."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from patch_options import TEXTS
from patch_scripts import edition_fonts
from port_fonts import COMPOSED, build, parse, western_letters

changed = {ord(c) for c in COMPOSED} | {ord("ß")}
german = edition_fonts("research/vfs-index.german.json")
originals = edition_fonts("research/vfs-index.json")
assert len(originals) == 22
for data in originals:
    line, cell, before = parse(data)
    assert build(line, cell, before) == data
    made = western_letters(data, german)
    line2, cell2, after = parse(made)
    assert (line, cell) == (line2, cell2) and before.keys() == after.keys()
    # The three smallest fonts draw these letters already, and the same way.
    different = {c for c in before if before[c] != after[c]}
    assert different <= changed and (different == changed or cell <= 13), (cell, different)
    widths = [g[0] for g in after.values()]
    assert widths == sorted(widths, reverse=True)
    # A composed letter keeps its base below the accent and is not the base itself.
    for letter, (base, _, _) in COMPOSED.items():
        a, b = after[ord(letter)], before[ord(base)]
        assert a[:4] == b[:4] and a[4] != b[4] and a[4][:cell // 3] == b[4][:cell // 3], letter

# No label may use another Latin-1 letter: the font still draws those as Cyrillic.
for language, texts in TEXTS.items():
    used = {c for value in texts.values() for c in str(value) if 0xC0 <= ord(c) <= 0xFF}
    assert {ord(c) for c in used} <= changed, (language, used)

for entry in json.loads((ROOT / "build/overrides/index.json").read_text(encoding="utf-8")):
    if "portfont_" in entry["path"]:
        glyphs = parse((ROOT / "build/overrides" / entry["file"]).read_bytes())[2]
        assert glyphs[ord("ö")] != glyphs[ord("ц")], entry["file"]
print("port fonts: 22 sizes, German and Polish letters drawn")
