"""Tests for entity state methods: is_turned_on, is_online, percentage, set_response."""

import pytest
from client.device import Device, Entity, TYPE_SWITCH, TYPE_DIMMER, TYPE_SHUTTER
from conftest import make_device_dict, make_manager_stub, build_status_response


class TestIsTurnedOn:
    def test_on_when_status_byte_is_255(self, four_button_device):
        response = build_status_response({0: 255})
        four_button_device.set_current_status_response(response)

        assert four_button_device.entities[0].is_turned_on() is True

    def test_off_when_status_byte_is_240(self, four_button_device):
        response = build_status_response({0: 240})
        four_button_device.set_current_status_response(response)

        assert four_button_device.entities[0].is_turned_on() is False

    def test_off_when_status_byte_is_zero(self, four_button_device):
        response = build_status_response({0: 0})
        four_button_device.set_current_status_response(response)

        assert four_button_device.entities[0].is_turned_on() is False

    def test_default_state_without_response(self, manager):
        """Entity with no response data should report off (default zeros)."""
        data = make_device_dict(button_names="A", button_types="1")
        device = Device.init_from(data, manager)

        assert device.entities[0].is_turned_on() is False


class TestIsOnline:
    def test_online_when_nonzero(self, four_button_device):
        response = build_status_response({0: 255})
        four_button_device.set_current_status_response(response)

        assert four_button_device.entities[0].is_online() is True

    def test_offline_when_zero(self, four_button_device):
        response = build_status_response({0: 0})
        four_button_device.set_current_status_response(response)

        assert four_button_device.entities[0].is_online() is False

    def test_online_with_off_value(self, four_button_device):
        """240 (OFF) is still online — just not turned on."""
        response = build_status_response({0: 240})
        four_button_device.set_current_status_response(response)

        assert four_button_device.entities[0].is_online() is True


class TestPercentage:
    def test_switch_returns_none(self, manager):
        data = make_device_dict(button_names="Light", button_types="1")
        device = Device.init_from(data, manager)
        response = build_status_response({0: 255})
        device.set_current_status_response(response)

        assert device.entities[0].percentage() is None

    def test_shutter_percentage_fully_closed(self, manager):
        data = make_device_dict(button_names="Blinds;", button_types="3,3")
        device = Device.init_from(data, manager)
        response = build_status_response({0: 240}, {0: 100})
        device.set_current_status_response(response)

        assert device.entities[0].percentage() == 1.0

    def test_shutter_percentage_fully_open(self, manager):
        data = make_device_dict(button_names="Blinds;", button_types="3,3")
        device = Device.init_from(data, manager)
        response = build_status_response({0: 240}, {0: 0})
        device.set_current_status_response(response)

        assert device.entities[0].percentage() == 0.0

    def test_shutter_percentage_half(self, manager):
        data = make_device_dict(button_names="Blinds;", button_types="3,3")
        device = Device.init_from(data, manager)
        response = build_status_response({0: 240}, {0: 50})
        device.set_current_status_response(response)

        assert device.entities[0].percentage() == 0.5

    def test_dimmer_percentage(self, manager):
        data = make_device_dict(button_names="Light", button_types="2")
        device = Device.init_from(data, manager)
        response = build_status_response({0: 255}, {0: 75})
        device.set_current_status_response(response)

        assert device.entities[0].percentage() == 0.75

    def test_percentage_clamped_above_100(self, manager):
        """Values above 100 should be clamped to 100."""
        data = make_device_dict(button_names="Blinds;", button_types="3,3")
        device = Device.init_from(data, manager)
        response = build_status_response({0: 240}, {0: 150})
        device.set_current_status_response(response)

        assert device.entities[0].percentage() == 1.0


    def test_issue_62_raw_diagnostics(self, manager):
        """Regression test: raw bytes from issue #62 diagnostics dump.

        The user's 4B panel had blinds at ~13% closed but HA showed 100% open.
        Byte 34 (offset 18+0+16) = 13, byte 37 (offset 18+0+19) = 0.
        The old code read byte 37 (0) instead of byte 34 (13).
        """
        raw = bytes([
            187, 91, 0, 0, 0, 3, 1, 2, 1, 102, 35, 5, 0, 0, 20,
            255, 240, 240, 240, 240, 0, 0, 240, 240, 240, 240,
            30, 29, 0, 0, 0, 0, 0, 0,
            13, 13, 0, 0, 0, 0, 0, 0,
            0, 0, 0, 0, 0, 0,
        ])
        data = make_device_dict(button_names="Balcony shades;Balcony shades down", button_types="3,3")
        device = Device.init_from(data, manager)
        device.set_current_status_response(raw)

        assert device.entities[0].percentage() == 0.13
        assert device.entities[1].percentage() == 0.13


# Captured from a 2R panel whose shutter pair sits on channels 3 and 4
# (0-based ids 2 and 3), with the blinds stopped at 20% closed. The panel
# pushed the first frame when the blinds stopped, and sent the second five
# seconds later in reply to a status poll. Byte 7 tells them apart: 2 is a
# push, 1 is a poll reply. The poll reply carries three extra bytes at 26-28
# (05 00 18), which move the percentage block from 34-41 to 37-44.
PUSH_FRAME_20_CLOSED = bytes.fromhex(
    "bb5b69691803010201120b030000060000f00000f0f000000000000000000000"
    "00000000141400000000000000001b72"
)
POLL_REPLY_20_CLOSED = bytes.fromhex(
    "bb5bc5c51803010101120b030000060000f00000f0f000000000050018000000"
    "00000000000000141400000000000c60"
)


def _two_r_shutter(manager):
    data = make_device_dict(
        button_names=";;Blinds;", button_types="0,0,3,3", device_type=6
    )
    return Device.init_from(data, manager)


class TestPollReplyLayout:
    def test_push_frame_percentage(self, manager):
        device = _two_r_shutter(manager)
        device.set_current_status_response(PUSH_FRAME_20_CLOSED)

        assert device.entities[0].percentage() == 0.2
        assert device.entities[1].percentage() == 0.2

    def test_poll_reply_percentage(self, manager):
        """A poll reply must not read as fully open."""
        device = _two_r_shutter(manager)
        device.set_current_status_response(POLL_REPLY_20_CLOSED)

        assert device.entities[0].percentage() == 0.2
        assert device.entities[1].percentage() == 0.2

    def test_poll_reply_after_push_keeps_position(self, manager):
        device = _two_r_shutter(manager)
        device.set_current_status_response(PUSH_FRAME_20_CLOSED)
        changed = device.set_current_status_response(POLL_REPLY_20_CLOSED)

        assert changed == []
        assert device.entities[0].percentage() == 0.2

    def test_poll_reply_percentage_change_detected(self, manager):
        device = _two_r_shutter(manager)
        device.set_current_status_response(PUSH_FRAME_20_CLOSED)
        moved = bytearray(POLL_REPLY_20_CLOSED)
        moved[18 + 2 + 19] = 50
        moved[18 + 3 + 19] = 50
        changed = device.set_current_status_response(bytes(moved))

        assert [e.id for e in changed] == [2, 3]
        assert device.entities[0].percentage() == 0.5


class TestSetResponse:
    def test_change_detected(self, manager):
        data = make_device_dict(button_names="A", button_types="1")
        device = Device.init_from(data, manager)
        entity = device.entities[0]

        response1 = build_status_response({0: 240})
        assert entity.set_response(response1) is True

        response2 = build_status_response({0: 255})
        assert entity.set_response(response2) is True

    def test_first_response_detected_even_when_status_is_zero(self, manager):
        data = make_device_dict(button_names="A", button_types="1")
        device = Device.init_from(data, manager)
        entity = device.entities[0]

        response = build_status_response({0: 0})

        assert entity.set_response(response) is True

    def test_no_change_detected(self, manager):
        data = make_device_dict(button_names="A", button_types="1")
        device = Device.init_from(data, manager)
        entity = device.entities[0]

        response = build_status_response({0: 240})
        entity.set_response(response)
        assert entity.set_response(response) is False

    def test_percentage_change_detected(self, manager):
        """set_response must detect percentage changes at offset 18+id+16."""
        data = make_device_dict(button_names="Blinds;", button_types="3,3")
        device = Device.init_from(data, manager)
        entity = device.entities[0]

        response1 = build_status_response({0: 240}, {0: 0})
        entity.set_response(response1)

        response2 = build_status_response({0: 240}, {0: 50})
        assert entity.set_response(response2) is True

    def test_percentage_no_change_not_detected(self, manager):
        """No false positive when only unrelated bytes differ."""
        data = make_device_dict(button_names="Blinds;", button_types="3,3")
        device = Device.init_from(data, manager)
        entity = device.entities[0]

        response = build_status_response({0: 240}, {0: 25})
        entity.set_response(response)
        assert entity.set_response(response) is False
