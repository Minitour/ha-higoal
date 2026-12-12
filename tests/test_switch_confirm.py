"""Switch writes go through the manager's confirmer; shutters and dimmers do not."""

from datetime import datetime
from unittest.mock import MagicMock

import pytest

from client.confirm import CONFIRM_TIMEOUT, CommandConfirmer
from client.device import TYPE_DIMMER, TYPE_SHUTTER, TYPE_SWITCH, Device
from client.manager import Manager
from client.mq import Message

from conftest import make_device_dict, make_manager_stub

ON = 0xFF
OFF = 0xF0


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def manager(clock):
    manager = Manager(username="user", password="pass")
    manager.mq = MagicMock()
    manager.mq.send_message.return_value = True
    manager.entity_listener = MagicMock()
    # Keep the periodic poll-all cycle out of the observed sends.
    manager._last_offline_check = datetime.now()
    manager.confirmer = CommandConfirmer(send=manager.send_command, clock=clock)
    return manager


@pytest.fixture
def device(manager):
    # switch, dimmer, shutter open, shutter close
    device = Device.init_from(
        make_device_dict(button_names="Light;Dimmer;Up;Down", button_types="1,2,3,3"),
        manager,
    )
    manager.device_map[device.identifier] = device
    return device


def sent_frames(manager):
    return [bytes(call.args[0]) for call in manager.mq.send_message.call_args_list]


def status_frame(device, statuses, push=False):
    frame = bytearray(48)
    frame[0:2] = b"\xbb\x5b"
    frame[6] = 0x01
    frame[7] = 0x02 if push else 0x01
    frame[9:13] = bytes(device.identifier)
    for channel in range(8):
        frame[18 + channel] = OFF
    for channel, value in statuses.items():
        frame[18 + channel] = value
    return Message(bytes(frame))


def entity(device, entity_type, index=0):
    return [e for e in device.entities if e.type == entity_type][index]


def test_switch_confirmed_by_push(manager, device, clock):
    switch = entity(device, TYPE_SWITCH)
    switch.turn_on()
    (cmd,) = sent_frames(manager)
    manager.on_sent(Message(cmd))

    manager.on_receive(status_frame(device, {switch.id: ON}, push=True))
    clock.advance(CONFIRM_TIMEOUT * 10)
    manager.on_tick()

    assert sent_frames(manager) == [cmd]
    assert manager.confirmer.pending_count() == 0
    assert switch.is_turned_on()


def test_dropped_switch_command_resent_on_tick(manager, device, clock):
    switch = entity(device, TYPE_SWITCH)
    switch.turn_off()
    (cmd,) = sent_frames(manager)
    manager.on_sent(Message(cmd))

    clock.advance(CONFIRM_TIMEOUT)
    manager.on_tick()

    assert sent_frames(manager) == [cmd, cmd]
    # The resend is not tracked twice.
    assert manager.confirmer.pending_count() == 1


def test_refused_switch_command_resent_once(manager, device):
    switch = entity(device, TYPE_SWITCH)
    manager.on_receive(status_frame(device, {switch.id: ON}))
    switch.turn_off()
    (cmd,) = sent_frames(manager)
    manager.on_sent(Message(cmd))

    manager.on_receive(status_frame(device, {switch.id: ON}, push=True))
    assert sent_frames(manager) == [cmd, cmd]

    manager.on_sent(Message(cmd))
    manager.on_receive(status_frame(device, {switch.id: OFF}, push=True))
    assert manager.confirmer.pending_count() == 0
    assert not switch.is_turned_on()


def test_shutter_and_dimmer_commands_are_not_tracked(manager, device, clock):
    dimmer = entity(device, TYPE_DIMMER)
    shutter_open = entity(device, TYPE_SHUTTER, 0)
    shutter_close = entity(device, TYPE_SHUTTER, 1)

    dimmer.turn_on()
    dimmer.turn_off()
    dimmer.set_percentage(0.5)
    shutter_open.turn_on()
    shutter_open.turn_off()
    shutter_close.turn_on()
    sent = sent_frames(manager)

    assert manager.confirmer.pending_count() == 0
    for cmd in sent:
        manager.on_sent(Message(cmd))
    clock.advance(CONFIRM_TIMEOUT * 10)
    manager.on_tick()
    assert sent_frames(manager) == sent


def test_entity_passes_confirm_channel_only_for_switches():
    stub = make_manager_stub()
    panel = Device.init_from(
        make_device_dict(button_names="Light;Dimmer;Up;Down", button_types="1,2,3,3"),
        stub,
    )
    switch, dimmer, shutter_open, shutter_close = panel.entities

    switch.turn_on()
    switch.turn_off()
    dimmer.turn_on()
    dimmer.set_percentage(0.4)
    shutter_open.turn_on()
    shutter_close.turn_off()

    assert stub.confirm_channels == [switch.id, switch.id, None, None, None, None]


def test_switch_write_with_extra_expectations(manager, device, clock):
    switch = entity(device, TYPE_SWITCH)
    dimmer = entity(device, TYPE_DIMMER)
    manager.on_receive(status_frame(device, {switch.id: ON, dimmer.id: ON}))
    switch.turn_on(expect={dimmer.id: OFF})
    (cmd,) = sent_frames(manager)
    manager.on_sent(Message(cmd))

    # Poll reply: the switch was already on, the other channel is unchanged.
    manager.on_receive(status_frame(device, {switch.id: ON, dimmer.id: ON}))
    assert manager.confirmer.pending_count() == 1

    clock.advance(CONFIRM_TIMEOUT)
    manager.on_tick()
    assert sent_frames(manager) == [cmd, cmd]

    manager.on_sent(Message(cmd))
    manager.on_receive(status_frame(device, {switch.id: ON, dimmer.id: OFF}, push=True))
    assert manager.confirmer.pending_count() == 0


def test_expect_requires_confirm_channel(manager, device):
    switch = entity(device, TYPE_SWITCH)

    with pytest.raises(ValueError, match="confirm_channel"):
        manager.send_command(device.status_command(), expect={switch.id: ON})
    assert sent_frames(manager) == []


def test_entity_passes_expectations_through():
    stub = make_manager_stub()
    panel = Device.init_from(
        make_device_dict(button_names="Light;Other", button_types="1,1"),
        stub,
    )
    light, other = panel.entities

    light.turn_on()
    light.turn_on(expect={other.id: OFF})
    light.turn_off(expect={other.id: OFF})

    assert stub.confirm_channels == [light.id] * 3
    assert stub.expectations == [None, {other.id: OFF}, {other.id: OFF}]
