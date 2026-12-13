"""Run the generated quality checkbox and its store through both editions' VM encodings."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from gscript_binary import Module
from patch_options import Check, Sites, TEXTS, build_apply, build_click
from patch_scripts import INDEXES, read_entry
from test_touch_native import VM


class Flag:
    def __init__(self, value):
        self.asInt = value


def main():
    cases = 0
    for index, language in INDEXES.items():
        original = read_entry(index, "Scripts\\ui\\main_menu.bin")
        for locked in (0, 1):
            for checked in (False, True):
                module = Module(original, legacy=language == "pl")
                sites = Sites(module)
                row = Check("PortSoundRate", "Sound quality", True, on="44", off="22")
                row.check = 0
                page = {"index": 0, "first_action": 100, "rows": [[row]]}
                apply = build_apply(module, page, TEXTS[language])
                click = build_click(module, sites, page, [sites.video_ctor], [sites.video_ctx])
                state = [checked]
                saved = []

                def control(method, *args):
                    if method == "getCheckBoxState":
                        assert args == (0,)
                        return state[0]
                    if method == "setCheckBoxState":
                        assert args[0] == 0
                        state[0] = args[1]
                        return None
                    if method == "handleMouseButtonLeft":
                        return 0
                    raise AssertionError((method, args))

                settings = {"PortSound44Only": Flag(locked), "PortSoundRate": "22"}
                globals = {11 if language == "pl" else 17: {"call": control}}
                named = {"Settings": settings, "saveSettings": lambda: saved.append(True),
                         "__externals__": {(sites.opt_ctx, 0): {0: 100}}}
                VM(module, globals, named).run(apply)
                assert settings["PortSoundRate"] == ("44" if locked or checked else "22")
                assert len(saved) == 1

                # The context-call instruction applies all controls in the actual game.
                # Stop there: the independently executed apply above checks its store.
                rows = list(module.instructions())
                stop = max(r["offset"] for r in rows if r["offset"] > click
                           and r.get("opcode") == 64 and r["register"] == 2)
                vm = VM(module, globals, named, {sites.handler: lambda regs, base: None})
                end, _ = vm.run(click, {-6: 0, -5: 0, -4: True}, stops=(stop,))
                assert end == stop
                assert state[0] == (True if locked else not checked)
                cases += 1
    print(f"PASS: {cases} real menu stores/toggles; 44 kHz lock and ordinary 22/44 choice, both VM encodings")


if __name__ == "__main__":
    main()
