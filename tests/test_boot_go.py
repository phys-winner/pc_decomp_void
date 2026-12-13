"""Title-menu /go starts the original new game, then the world command runs."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from gscript_binary import Module
from patch_scripts import patch_boot_location, read_entry
from test_touch_native import VM


class Setting:
    def __init__(self, value):
        self.asInt = value


def patched(index, legacy):
    data = read_entry(index, r"Scripts\game.bin")
    module = Module(data, legacy=legacy)
    original = bytes(module.code)
    info = patch_boot_location(module, "ru" if not legacy else "pl")
    payload = module.encode()
    check = Module(payload, legacy=legacy)
    allowed = {int(site, 16) + n for site in info["sites"] for n in range(16)}
    changed = [i for i in range(len(original)) if check.code[i] != original[i]]
    assert set(changed) <= allowed, [hex(i) for i in changed if i not in allowed]
    fresh = Module(data, legacy=legacy)
    assert check.pool[:len(fresh.pool)] == fresh.pool
    return check, info


def jump_target(module, at):
    row = next(r for r in module.instructions() if r["offset"] == at)
    assert row["opcode"] == 54
    return row["operands"][0]


def run_render(module, boot):
    settings = {"PortBootGo": Setting(boot)}
    calls = {}

    def called(regs, base):
        calls["arg"] = regs[base - 1]
        calls["base"] = base

    start = next(m["code_offset"] for c in module.contexts for m in c["methods"] if m["name"] == "render")
    original = jump_target(module, start + 8)
    # The copied render prologue is the first op 12 in the trampoline.
    body = [r for r in module.instructions() if r["offset"] >= original]
    stop = next(r["offset"] for r in body if r.get("opcode") == 12)
    vm = VM(module, named={"Settings": settings, "__externals__": {}}, calls={method_offset(module): called})
    pc, _ = vm.run(start, stops=(stop,))
    assert pc == stop
    return settings, calls


def method_offset(module):
    return next(m["code_offset"] for c in module.contexts for m in c["methods"] if m["name"] == "onMainMenuNewGame")


def run_ready(module, info):
    sent = []
    at = jump_target(module, int(info["sites"][1], 16))
    vm = VM(module, named={"executeConsoleCommand": lambda text: sent.append(text)})
    pc, regs = vm.run(at)
    assert pc is None and sent == ["port_world_ready"]
    return regs


for index, legacy in (("research/vfs-index.json", False), ("research/vfs-index.polish.json", True)):
    module, info = patched(index, legacy)
    assert len(info["sites"]) == 2
    idle, idle_calls = run_render(module, 0)
    assert idle_calls == {} and idle["PortBootGo"].asInt == 0
    armed, armed_calls = run_render(module, 18)
    assert armed["PortBootGo"] == "0"
    assert armed_calls["base"] == 1 and armed_calls["arg"] is False
    run_ready(module, info)

print("PASS: menu /go boots onMainMenuNewGame(false) and publishes port_world_ready")
