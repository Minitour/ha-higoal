"""Tests for the PT boiler timer panel model."""

import pytest
from client.device import TYPE_SWITCH, Device
from client.pt import (
    POWER_CHANNEL,
    PRESET_CHANNELS,
    PT_CHANNELS,
    SMART_BUTTON_CHANNEL,
    PtPanel,
    PtState,
)
from conftest import PT_BUTTON_TYPES, build_pt_status, make_device_dict

ON = 0xFF
OFF = 0xF0


def make_pt_device(manager, **kwargs):
    data = make_device_dict(
        device_type=3,
        name="Boiler",
        button_names=";;;;;;;",
        button_types=PT_BUTTON_TYPES,
        **kwargs,
    )
    return Device.init_from(data, manager)


# Payloads captured from a real PT panel (channels 0..7).
CAPTURED = [
    ("all off", "f0f0f0f0f0f0f0f0", PtState(False, None, False)),
    ("power only", "f0fff0f0f0f0f0f0", PtState(True, None, False)),
    ("15 min", "f0fff0f0f0f0fff0", PtState(True, 15, False)),
    ("30 min", "fffff0f0f0f0fff0", PtState(True, 30, False)),
    ("45 min", "fffffff0f0f0fff0", PtState(True, 45, False)),
    ("60 min", "fffffff0fff0fff0", PtState(True, 60, False)),
    ("90 min", "fffffff0fff0ffff", PtState(True, 90, False)),
    ("120 min", "fffffff0ffffffff", PtState(True, 120, False)),
    ("90 min + SB", "fffffffffff0ffff", PtState(True, 90, True)),
]


class TestPtState:
    @pytest.mark.parametrize(
        ("channels", "expected"),
        [(c, e) for _, c, e in CAPTURED],
        ids=[label for label, _, _ in CAPTURED],
    )
    def test_decodes_captured_payloads(self, channels, expected):
        assert PtState.from_status(build_pt_status(channels)) == expected

    def test_smart_button_alone_does_not_start_timer(self):
        state = PtState.from_status(build_pt_status("f0f0f0fff0f0f0f0"))

        assert state == PtState(power=False, timer_minutes=None, smart_button=True)

    def test_no_timer_reported_while_power_is_off(self):
        # Presets never stay lit without power; if they ever did, the boiler
        # isn't heating, so report no running timer.
        state = PtState.from_status(build_pt_status("fff0f0f0f0f0f0f0"))

        assert state.timer_minutes is None

    def test_panel_state_via_device(self, manager):
        device = make_pt_device(manager)
        panel = PtPanel.for_device(device)

        assert panel.state is None

        device.set_current_status_response(build_pt_status("fffffff0f0f0fff0"))

        assert panel.state == PtState(power=True, timer_minutes=45, smart_button=False)


class TestPtDeviceConstruction:
    def test_detected_by_model(self, manager):
        device = make_pt_device(manager)

        assert device.model_name == "PT"
        assert PtPanel.for_device(device) is not None

    @pytest.mark.parametrize("device_type", [3, 13, 18, 26])
    def test_all_pt_device_types_detected(self, manager, device_type):
        data = make_device_dict(
            device_type=device_type,
            button_names=";;;;;;;",
            button_types=PT_BUTTON_TYPES,
        )
        device = Device.init_from(data, manager)

        assert PtPanel.for_device(device) is not None

    def test_non_pt_device_has_no_panel(self, four_button_device):
        assert PtPanel.for_device(four_button_device) is None

    def test_smart_button_channel_exists_despite_button_type_zero(self, manager):
        device = make_pt_device(manager)

        assert [e.id for e in device.entities] == list(range(8))
        assert SMART_BUTTON_CHANNEL in [e.id for e in device.entities]
        assert all(e.type == TYPE_SWITCH for e in device.entities)

    def test_channels_created_even_when_cloud_lists_fewer(self, manager):
        data = make_device_dict(device_type=3, button_names="", button_types="1")
        device = Device.init_from(data, manager)

        assert [e.id for e in device.entities] == list(PT_CHANNELS)

    def test_channel_accessors(self, manager):
        panel = PtPanel.for_device(make_pt_device(manager))

        assert panel.power.id == POWER_CHANNEL == 1
        assert panel.smart_button.id == SMART_BUTTON_CHANNEL == 3
        assert {m: panel.preset(m).id for m in PRESET_CHANNELS} == {
            15: 6,
            30: 0,
            45: 2,
            60: 4,
            90: 7,
            120: 5,
        }

    def test_unknown_preset_rejected(self, manager):
        panel = PtPanel.for_device(make_pt_device(manager))

        with pytest.raises(ValueError, match="preset"):
            panel.preset(20)

    def test_name_falls_back_to_device_id(self, manager):
        data = make_device_dict(
            device_id="ZCLCBZ",
            device_type=3,
            name=" ",
            button_names="",
            button_types=PT_BUTTON_TYPES,
        )
        panel = PtPanel.for_device(Device.init_from(data, manager))

        assert panel.name == "ZCLCBZ"


def assert_single_command(manager, device, channel, action):
    assert len(manager.sent_commands) == 1
    cmd = manager.sent_commands[0]
    assert cmd[7] == 0x02  # write, not a status read
    assert cmd[14] == device.type
    channel_bytes = cmd[18:26]
    expected = bytearray(8)
    expected[channel] = action
    assert channel_bytes == bytes(expected)
    # switch commands carry no percentage byte
    assert cmd[34:42] == bytes(8)


class TestPtCommands:
    def test_power_on(self, manager):
        device = make_pt_device(manager)
        PtPanel.for_device(device).turn_power_on()

        assert_single_command(manager, device, channel=1, action=ON)

    def test_power_off(self, manager):
        device = make_pt_device(manager)
        PtPanel.for_device(device).turn_power_off()

        assert_single_command(manager, device, channel=1, action=OFF)

    @pytest.mark.parametrize(
        ("minutes", "channel"),
        [(15, 6), (30, 0), (45, 2), (60, 4), (90, 7), (120, 5)],
    )
    def test_start_timer_presses_preset(self, manager, minutes, channel):
        device = make_pt_device(manager)
        PtPanel.for_device(device).start_timer(minutes)

        assert_single_command(manager, device, channel=channel, action=ON)

    def test_smart_button_on(self, manager):
        device = make_pt_device(manager)
        PtPanel.for_device(device).set_smart_button(True)

        assert_single_command(manager, device, channel=3, action=ON)

    def test_smart_button_off(self, manager):
        device = make_pt_device(manager)
        PtPanel.for_device(device).set_smart_button(False)

        assert_single_command(manager, device, channel=3, action=OFF)
