"""Compile the ESPHome component's framework-free core on the host and cross-check it
against the Python decoder on every raw capture fixture (docs/design.md §9)."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from spa2mqtt.definitions import TubDefinition

from .conftest import CAPTURES, frames_of

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "esphome" / "components" / "spa_bus"
CXX = shutil.which("g++") or shutil.which("clang++")


def esphome_definition_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("spa_bus_definition", COMPONENT / "definition.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def replay_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if CXX is None:
        pytest.skip("no C++ compiler")
    out = tmp_path_factory.mktemp("cpp")
    defn = esphome_definition_module().load("jacuzzi_j235")
    (out / "definition.inc").write_text("\n".join(esphome_definition_module().cpp_setup_lines(defn, "core")) + "\n")
    binary = out / "replay"
    cmd = [
        CXX,
        "-std=c++17",
        "-O1",
        "-Wall",
        "-Wextra",
        "-Werror",
        f"-I{COMPONENT}",
        f"-I{out}",
        str(ROOT / "tests" / "cpp" / "replay_main.cpp"),
        str(COMPONENT / "spa_protocol.cpp"),
        "-o",
        str(binary),
    ]
    subprocess.run(cmd, check=True)
    return binary


def test_cpp_self_checks(replay_binary: Path) -> None:
    subprocess.run([str(replay_binary)], check=True)


def test_esphome_loader_agrees_with_python_loader(j235: TubDefinition) -> None:
    mod = esphome_definition_module()
    raw = mod.load("jacuzzi_j235")
    # spa_bus decodes the status frame and the extra frames (J235 lights), in definition order
    assert mod.field_keys(raw) == list(j235.fields)
    assert mod.field_args(raw, "light_mode")["frame"] == 1
    assert mod.field_args(raw, "water_temperature")["frame"] == 0
    assert {e["key"] for e in raw["entities"]} == {e.key for e in j235.entities}


@pytest.mark.parametrize("capture", sorted((CAPTURES / "raw").glob("*.log")), ids=lambda p: p.name)
def test_cpp_decode_matches_python(replay_binary: Path, capture: Path, j235: TubDefinition) -> None:
    proc = subprocess.run([str(replay_binary), str(capture)], check=True, capture_output=True, text=True)
    keys = list(j235.fields)  # status and lights (CA) fields, as the ESPHome loader orders them
    cpp: dict[int, dict[str, object]] = {}
    for line in proc.stdout.splitlines():
        frame_s, idx_s, kind, value = line.split(" ", 3)
        parsed: object = {"B": lambda v: v == "1", "N": float, "E": str, "-": lambda v: None}[kind](value)
        cpp.setdefault(int(frame_s), {})[keys[int(idx_s)]] = parsed

    from spa2mqtt.tub import Tub

    tub = Tub(j235)
    py: dict[int, dict[str, object]] = {}

    def collect(changed: dict[str, object]) -> None:
        def norm(v: object) -> object:
            return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v

        py.setdefault(tub.state.status_frames, {}).update({k: norm(v) for k, v in changed.items()})

    tub.subscribe(collect)  # type: ignore[arg-type]
    for f in frames_of(capture):
        tub.on_frame(f)
    assert cpp == py
    assert "crc_errors=0" in proc.stderr
    if "labelled" in capture.name:  # D7: the owner's light presses (protocol.md §3.5)
        modes = [v["light_mode"] for _, v in sorted(cpp.items()) if "light_mode" in v]
        assert {"blend", "blue", "violet", "red", "amber", "green", "aqua", "white"} <= set(modes)


def test_esphome_keystream_matches_python(j235: TubDefinition) -> None:
    raw = esphome_definition_module().load("jacuzzi_j235")
    assert bytes(esphome_definition_module().keystream(raw)) == j235.status_stream


def test_esphome_rejects_the_plain_definition() -> None:
    mod = esphome_definition_module()
    with pytest.raises(mod.DefinitionError, match="not supported by spa_bus"):
        mod.load("jacuzzi_j345")


def test_generator_skips_bridge_only_definitions() -> None:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "gen_esphome_package.py"), "--check"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout
    assert "skipped jacuzzi_j345.yaml" in proc.stdout
    assert not (ROOT / "esphome" / "packages" / "jacuzzi_j345.yaml").exists()
    assert (ROOT / "esphome" / "packages" / "jacuzzi_j235.yaml").is_file()


@pytest.mark.parametrize("seed", range(12))
def test_cpp_toggle_controller_matches_python(replay_binary: Path, seed: int) -> None:
    """Random status sequences through spa2mqtt.tub.control.ToggleController and its C++ port
    (the ESPHome switches) give the same presses, completions and give-ups."""
    import random

    from spa2mqtt.tub.control import ToggleController

    rng = random.Random(seed)
    confirm, max_presses = rng.randint(1, 6), rng.randint(1, 4)
    presses: list[int] = []
    py = ToggleController(lambda: presses.append(1), confirm_frames=confirm, max_presses=max_presses)
    script: list[str] = []
    expected: list[str] = []
    state, progress = rng.randint(0, 1), rng.randint(0, 2)
    for _ in range(400):
        r = rng.random()
        if r < 0.06:
            on = rng.randint(0, 1)
            script.append(f"T {on}")
            py.set_target(bool(on))
            continue
        if r < 0.08:
            script.append("C")
            py.cancel()
            continue
        if rng.random() < 0.3:
            state = rng.randint(0, 1)
        if rng.random() < 0.3:
            progress = rng.randint(0, 2)
        has_progress = seed % 2 == 0
        off = rng.choice([-1, 0, 1]) if seed % 3 == 0 else -1
        unknown = rng.random() < 0.05
        queued = int(rng.random() < 0.15)
        s_state = -1 if unknown else state
        s_progress = progress if has_progress else -1
        script.append(f"S {s_state} {s_progress} {off} {queued}")
        before, target_before = len(presses), py.target
        py._press_queued = lambda q=queued: bool(q)
        py.on_status(
            None if unknown else bool(state), s_progress if has_progress else None, None if off < 0 else bool(off)
        )
        if len(presses) > before:
            action = "P"
        elif target_before is not None and py.target is None:
            effective = off if (target_before is False and off >= 0) else s_state
            # reached: "done" only if it took presses; not reached: gave up
            action = ("D" if py.presses else "-") if effective == int(target_before) else "G"
        else:
            action = "-"
        expected.append(f"{action} {-1 if py.target is None else int(py.target)}")
    proc = subprocess.run(
        [str(replay_binary), "--toggle", str(confirm), str(max_presses)],
        input="\n".join(script) + "\n",
        check=True,
        capture_output=True,
        text=True,
    )
    got = proc.stdout.splitlines()
    assert got == expected


@pytest.mark.parametrize("seed", range(12))
def test_cpp_preset_controller_matches_python(replay_binary: Path, seed: int) -> None:
    """Random mode sequences through spa2mqtt.tub.control.PresetController and its C++ port
    (the ESPHome Light Preset select) give the same presses, completions and give-ups."""
    import random

    from spa2mqtt.tub.control import PresetController

    rng = random.Random(1000 + seed)
    modes = ["off", "blend", "blend paused", "blue", "red", "white"]
    confirm, off_confirm, max_presses = rng.randint(1, 6), rng.randint(1, 12), rng.randint(1, 8)
    presses: list[int] = []
    queued = [False]
    py = PresetController(
        lambda: presses.append(1),
        off_option="off",
        confirm_frames=confirm,
        off_confirm_frames=off_confirm,
        max_presses=max_presses,
        press_queued=lambda: queued[0],
    )
    script: list[str] = []
    expected: list[str] = []
    mode = rng.choice(modes)
    for _ in range(500):
        r = rng.random()
        if r < 0.05:
            target = rng.choice(modes)
            script.append(f"T {target.replace(' ', '_')}")
            py.set_target(target)
            continue
        if r < 0.07:
            script.append("C")
            py.cancel()
            continue
        if rng.random() < 0.25:
            mode = rng.choice(modes)
        unknown = rng.random() < 0.05
        queued[0] = rng.random() < 0.15
        script.append(f"S {'-' if unknown else mode.replace(' ', '_')} {int(queued[0])}")
        before, target_before = len(presses), py.target
        py.on_status(None if unknown else mode)
        if len(presses) > before:
            action = "P"
        elif target_before is not None and py.target is None:
            action = ("D" if py.presses else "-") if mode == target_before else "G"
        else:
            action = "-"
        expected.append(f"{action} {'-' if py.target is None else py.target.replace(' ', '_')}")
    proc = subprocess.run(
        [str(replay_binary), "--preset", str(confirm), str(off_confirm), str(max_presses), "off"],
        input="\n".join(script) + "\n",
        check=True,
        capture_output=True,
        text=True,
    )
    assert proc.stdout.splitlines() == expected
