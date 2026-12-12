import sys
from pathlib import Path

# Make the integration's ``client`` package importable as a top-level package.
# Append rather than prepend: the integration has a ``select.py`` platform that
# would otherwise shadow the standard library ``select`` module (asyncio needs it).
sys.path.append(str(Path(__file__).resolve().parents[1] / "custom_components" / "higoal"))

import pytest
from unittest.mock import MagicMock

from client.device import Device, Entity, TYPE_SWITCH, TYPE_DIMMER, TYPE_SHUTTER


def make_manager_stub():
    """Create a minimal manager stub that records sent commands."""
    manager = MagicMock()
    manager.sent_commands = []
    manager.confirm_channels = []
    manager.expectations = []

    def send_command(data, confirm_channel=None, expect=None):
        manager.sent_commands.append(data)
        manager.confirm_channels.append(confirm_channel)
        manager.expectations.append(expect)

    manager.send_command = send_command
    return manager


def make_device_dict(
    *,
    device_id="ABCD1234",
    device_type=5,
    name="Test Panel",
    button_names="Light;Open;",
    button_types="1,3,3",
    room_id="room1",
    home_id="home1",
    ssid="wifi",
    mac="AA:BB:CC:DD:EE:FF",
    version="1.0.0",
):
    """Build a dict matching the shape returned by the HIGOAL API."""
    return {
        "id": device_id,
        "type": device_type,
        "name": name,
        "buttonName": button_names,
        "buttonType": button_types,
        "roomId": room_id,
        "homeId": home_id,
        "ssid": ssid,
        "mac": mac,
        "version": version,
    }


@pytest.fixture
def manager():
    return make_manager_stub()


@pytest.fixture
def four_button_device(manager):
    """4B panel: buttons 0+1 = switches, buttons 2+3 = shutter pair (open, close)."""
    data = make_device_dict(
        button_names="Living Room;Hall;Blinds Up;",
        button_types="1,1,3,3",
    )
    return Device.init_from(data, manager)


@pytest.fixture
def shutter_no_close(manager):
    """Shutter open-button is the last entity — no close button available."""
    data = make_device_dict(
        button_names="Blinds Up",
        button_types="3",
    )
    return Device.init_from(data, manager)


@pytest.fixture
def shutter_next_is_switch(manager):
    """Shutter open-button followed by a regular switch — not a valid pair."""
    data = make_device_dict(
        button_names="Blinds Up;Hall Light",
        button_types="3,1",
    )
    return Device.init_from(data, manager)


def build_status_response(entity_statuses: dict[int, int], percentages: dict[int, int] | None = None) -> bytes:
    """Build a 48-byte status response with given entity values.

    entity_statuses: {entity_id: status_byte}  (e.g. 255=ON, 240=OFF, 0=OFFLINE)
    percentages: {entity_id: percentage_byte}  (0-100), placed at offset 18+id+16
    """
    data = bytearray(48)
    for eid, val in entity_statuses.items():
        data[18 + eid] = val
    if percentages:
        for eid, val in percentages.items():
            data[18 + eid + 16] = val
    return bytes(data)


# The cloud's buttonType for a PT boiler panel: type 0 for channel 3 (the
# smart button), type 1 for the rest.
PT_BUTTON_TYPES = "1,1,1,0,1,1,1,1"


def build_pt_status(channels: str) -> bytes:
    """Build a 48-byte status response from a captured PT panel payload.

    channels: hex for the eight channel bytes 0..7 (e.g. "f0fff0f0f0f0f0f0").
    Bytes 13..17 carry the header seen on a real panel (01 03 ff f0 f0).
    """
    data = bytearray(48)
    data[13:18] = bytes.fromhex("0103fff0f0")
    data[18:26] = bytes.fromhex(channels)
    return bytes(data)
