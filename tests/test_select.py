"""J235 Light Preset: one light button stepped until Light Mode reads the chosen mode (#38).

The mock board models the topside (protocol.md §3.5): off -> blend on a press, a press within
the step window moves to the next mode, a press after it turns the light off.
"""

from __future__ import annotations

from typing import Any

import pytest

from spa2mqtt.definitions import DefinitionError, TubDefinition
from spa2mqtt.definitions.loader import parse_definition
from spa2mqtt.definitions.model import SelectEntity
from spa2mqtt.ha import DiscoveryConfig, build_discovery
from spa2mqtt.ha.bridge import MqttBridge, MqttSettings
from spa2mqtt.transport import TransmitForbidden
from spa2mqtt.tub import Tub

from .mockboard import LIGHT_STEPS, MockBoard
from .test_bus_control import run
from .test_ha import FakeClient
from .test_switch import LIGHT, codes, raw, switch

MODES = ["blend", "blend paused", "blue", "violet", "red", "amber", "green", "aqua", "white"]


def settle(tub: Tub, board: MockBoard, limit: int = 200) -> None:
    """Run until the preset has reached its target (or given up), and no longer."""
    for _ in range(limit):
        if tub.selects["light_preset"].target is None:
            return
        run(tub, board, 1)
    raise AssertionError("preset did not settle")


def preset(j235: TubDefinition) -> SelectEntity:
    e = j235.entity("light_preset")
    assert isinstance(e, SelectEntity)
    return e


def test_definition_offers_every_light_mode(j235: TubDefinition) -> None:
    e = preset(j235)
    assert e.options == ("off", *MODES) and e.off_option == "off" and e.field == "light_mode"


@pytest.mark.parametrize(("target", "presses"), [(m, i + 1) for i, m in enumerate(MODES)])
def test_from_off_each_mode_takes_one_press_per_step(j235: TubDefinition, target: str, presses: int) -> None:
    tub = Tub(j235, transmit=True)
    board = MockBoard()
    run(tub, board, 5)
    tub.set_select("light_preset", target)
    run(tub, board, 120)
    assert tub.state.values["light_mode"] == target
    assert codes(board) == [LIGHT] * presses
    assert tub.selects["light_preset"].target is None


def test_from_a_colour_after_a_pause_goes_off_then_round(j235: TubDefinition) -> None:
    """The window has lapsed: the first press turns the light off, the next turns it on in blend."""
    tub = Tub(j235, transmit=True)
    board = MockBoard(light_mode=LIGHT_STEPS[MODES.index("red")])
    run(tub, board, 5)
    tub.set_select("light_preset", "amber")
    run(tub, board, 150)
    assert tub.state.values["light_mode"] == "amber"
    assert codes(board) == [LIGHT] * (2 + MODES.index("amber"))


def test_next_mode_right_after_a_preset_is_one_press(j235: TubDefinition) -> None:
    tub = Tub(j235, transmit=True)
    board = MockBoard()
    run(tub, board, 5)
    tub.set_select("light_preset", "blue")
    settle(tub, board)
    tub.set_select("light_preset", "violet")  # still inside the step window
    settle(tub, board)
    assert tub.state.values["light_mode"] == "violet"
    assert codes(board) == [LIGHT] * 4


def test_wraps_past_white(j235: TubDefinition) -> None:
    tub = Tub(j235, transmit=True)
    board = MockBoard()
    run(tub, board, 5)
    tub.set_select("light_preset", "white")
    settle(tub, board)
    tub.set_select("light_preset", "blend")
    settle(tub, board)
    assert tub.state.values["light_mode"] == "blend"
    assert codes(board) == [LIGHT] * 10  # white -> blend is one more step on the mock board


def test_no_press_when_already_there(j235: TubDefinition) -> None:
    tub = Tub(j235, transmit=True)
    board = MockBoard(light_mode=LIGHT_STEPS[MODES.index("green")])
    run(tub, board, 5)
    tub.set_select("light_preset", "green")
    run(tub, board, 30)
    assert board.presses == []


def test_off_soon_after_a_preset_waits_out_the_step_window(j235: TubDefinition) -> None:
    tub = Tub(j235, transmit=True)
    board = MockBoard()
    run(tub, board, 5)
    tub.set_select("light_preset", "blue")
    settle(tub, board)
    n = len(board.presses)
    tub.set_select("light_preset", "off")
    settle(tub, board)
    assert board.light_mode == 0 and tub.state.values["light_mode"] == "off"
    assert codes(board)[n:] == [LIGHT, LIGHT]  # the first only steps the colour; the second, late, turns off


def test_a_lost_press_is_retried(j235: TubDefinition) -> None:
    tub = Tub(j235, transmit=True)
    board = MockBoard(ignore_presses=1)
    run(tub, board, 5)
    tub.set_select("light_preset", "blend")
    run(tub, board, 60)
    assert tub.state.values["light_mode"] == "blend"
    assert codes(board) == [LIGHT, LIGHT]


def test_gives_up_after_max_presses(j235: TubDefinition, caplog: pytest.LogCaptureFixture) -> None:
    tub = Tub(j235, transmit=True)
    board = MockBoard(ignore_presses=100)
    run(tub, board, 5)
    tub.set_select("light_preset", "red")
    run(tub, board, 400)
    assert len(board.presses) == preset(j235).max_presses
    assert tub.selects["light_preset"].target is None
    assert "did not reach red" in caplog.text


def test_refused_without_transmit_or_with_an_unknown_option(j235: TubDefinition) -> None:
    with pytest.raises(TransmitForbidden):
        Tub(j235, transmit=False).set_select("light_preset", "red")
    with pytest.raises(ValueError, match="not one of"):
        Tub(j235, transmit=True).set_select("light_preset", "purple")


def test_discovery_state_and_command(j235: TubDefinition, caplog: pytest.LogCaptureFixture) -> None:
    by_key = {e.entity.key: e for e in build_discovery(j235, DiscoveryConfig())}
    sel = by_key["light_preset"]
    assert sel.config_topic.startswith("homeassistant/select/")
    assert sel.payload["options"] == ["off", *MODES]
    assert sel.payload["command_topic"] == "spa2mqtt/jacuzzi_j235/light_preset/set"
    assert {"topic": "spa2mqtt/jacuzzi_j235/control/availability"} in sel.payload["availability"]

    tub = Tub(j235, transmit=True)
    client = FakeClient()
    bridge = MqttBridge(tub, j235, DiscoveryConfig(), MqttSettings(), client=client)
    board = MockBoard()
    run(tub, board, 5)
    assert ("spa2mqtt/jacuzzi_j235/light_preset/state", "off", False) in client.published
    bridge.handle_command("spa2mqtt/jacuzzi_j235/light_preset/set", "violet")
    run(tub, board, 100)
    assert ("spa2mqtt/jacuzzi_j235/light_preset/state", "violet", False) in client.published
    bridge.handle_command("spa2mqtt/jacuzzi_j235/light_preset/set", "purple")
    assert "bad payload 'purple'" in caplog.text


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda s: s.update(field="setpoint"), "needs a field with a map"),
        (lambda s: s.update(options=["off", "purple"]), r"options \['purple'\]"),
        (lambda s: s.update(options=["red", "red"]), "duplicate options"),
        (lambda s: s.update(off_option="dark"), "off_option 'dark' is not an option"),
        (lambda s: s.update(press="nope"), "unknown button 'nope'"),
        (lambda s: s.update(max_presses=0), "schema violation"),
    ],
)
def test_broken_selects_are_rejected(mutate: Any, message: str) -> None:
    data = raw("jacuzzi_j235")
    mutate(switch(data, "light_preset"))
    with pytest.raises(DefinitionError, match=message):
        parse_definition(data, "test")
