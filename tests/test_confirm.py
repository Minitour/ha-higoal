"""CommandConfirmer: confirm switch writes, resend dropped or refused ones."""

import logging

import pytest

from client.confirm import CONFIRM_TIMEOUT, MAX_RESENDS, CommandConfirmer
from client.utils import generate_command

ON = 0xFF
OFF = 0xF0
DEVICE_ID = "ABCD1234"
DEVICE_TYPE = 5


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def write_command(channel, action, device_id=DEVICE_ID):
    return generate_command(
        device_id=device_id,
        device_type=DEVICE_TYPE,
        read_only=False,
        entity=channel,
        entity_type=1,
        action=action,
    )


def status_frame(command, statuses, push=False):
    """bb5b status frame for the command's device; statuses = {channel: byte}."""
    frame = bytearray(48)
    frame[0:2] = b"\xbb\x5b"
    frame[6] = 0x01
    frame[7] = 0x02 if push else 0x01
    frame[9:13] = command[9:13]
    frame[14] = command[14]
    for channel in range(8):
        frame[18 + channel] = OFF
    for channel, value in statuses.items():
        frame[18 + channel] = value
    return bytes(frame)


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def sent():
    return []


@pytest.fixture
def confirmer(clock, sent):
    return CommandConfirmer(send=sent.append, clock=clock)


def send_tracked(confirmer, command, channel):
    """Track a command and simulate the sender thread writing it."""
    confirmer.track(command, channel)
    confirmer.on_sent(command)


def test_confirmed_by_push_needs_no_resend(confirmer, clock, sent):
    cmd = write_command(1, ON)
    send_tracked(confirmer, cmd, 1)

    confirmer.on_status(status_frame(cmd, {1: ON}, push=True))
    clock.advance(CONFIRM_TIMEOUT * 10)
    confirmer.check_timeouts()

    assert sent == []
    assert confirmer.pending_count() == 0


def test_confirmed_by_poll_reply(confirmer, sent):
    cmd = write_command(2, OFF)
    send_tracked(confirmer, cmd, 2)

    confirmer.on_status(status_frame(cmd, {2: OFF}))

    assert confirmer.pending_count() == 0
    assert sent == []


def test_dropped_command_is_resent_after_timeout(confirmer, clock, sent):
    cmd = write_command(0, ON)
    send_tracked(confirmer, cmd, 0)

    clock.advance(CONFIRM_TIMEOUT - 0.1)
    confirmer.check_timeouts()
    assert sent == []

    clock.advance(0.2)
    confirmer.check_timeouts()
    assert sent == [cmd]

    confirmer.on_sent(cmd)
    confirmer.on_status(status_frame(cmd, {0: ON}, push=True))
    assert confirmer.pending_count() == 0


def test_timeout_clock_starts_when_command_leaves_the_queue(confirmer, clock, sent):
    cmd = write_command(0, ON)
    confirmer.track(cmd, 0)

    # Stuck behind other queued messages for longer than the timeout.
    clock.advance(CONFIRM_TIMEOUT * 2)
    confirmer.check_timeouts()
    assert sent == []

    confirmer.on_sent(cmd)
    clock.advance(CONFIRM_TIMEOUT)
    confirmer.check_timeouts()
    assert sent == [cmd]


def test_bounded_resends_then_give_up(confirmer, clock, sent, caplog):
    cmd = write_command(3, OFF)
    send_tracked(confirmer, cmd, 3)

    with caplog.at_level(logging.WARNING, logger="client.confirm"):
        for _ in range(MAX_RESENDS + 3):
            clock.advance(CONFIRM_TIMEOUT)
            confirmer.check_timeouts()
            confirmer.on_sent(cmd)
            # Poll replies keep showing the old state.
            confirmer.on_status(status_frame(cmd, {3: ON}))

    assert sent == [cmd] * MAX_RESENDS
    assert confirmer.pending_count() == 0
    assert "channel 4" in caplog.text
    assert "giving up" in caplog.text


def test_poll_reply_with_old_state_is_not_a_refusal(confirmer, sent):
    cmd = write_command(1, OFF)
    send_tracked(confirmer, cmd, 1)

    confirmer.on_status(status_frame(cmd, {1: ON}))

    assert sent == []
    assert confirmer.pending_count() == 1


def test_refusal_gets_one_resend_that_succeeds(confirmer, sent):
    cmd = write_command(5, OFF)
    send_tracked(confirmer, cmd, 5)

    confirmer.on_status(status_frame(cmd, {5: ON}, push=True))
    assert sent == [cmd]

    confirmer.on_sent(cmd)
    confirmer.on_status(status_frame(cmd, {5: OFF}, push=True))
    assert confirmer.pending_count() == 0
    assert sent == [cmd]


def test_refused_twice_gives_up(confirmer, clock, sent, caplog):
    cmd = write_command(5, OFF)
    send_tracked(confirmer, cmd, 5)

    with caplog.at_level(logging.INFO, logger="client.confirm"):
        confirmer.on_status(status_frame(cmd, {5: ON}, push=True))
        confirmer.on_sent(cmd)
        confirmer.on_status(status_frame(cmd, {5: ON}, push=True))

    assert sent == [cmd]
    assert confirmer.pending_count() == 0
    assert "refused" in caplog.text

    # Nothing left to time out.
    clock.advance(CONFIRM_TIMEOUT * 10)
    confirmer.check_timeouts()
    assert sent == [cmd]


def test_push_before_command_left_queue_is_not_a_refusal(confirmer, sent):
    cmd = write_command(1, ON)
    confirmer.track(cmd, 1)

    confirmer.on_status(status_frame(cmd, {1: OFF}, push=True))

    assert sent == []
    assert confirmer.pending_count() == 1


def test_push_confirming_another_channel_is_not_a_refusal(confirmer, sent):
    first = write_command(0, ON)
    second = write_command(1, ON)
    send_tracked(confirmer, first, 0)
    send_tracked(confirmer, second, 1)

    # The panel's answer to the first write, before it handled the second.
    confirmer.on_status(status_frame(first, {0: ON}, push=True))

    assert sent == []
    assert confirmer.pending_count() == 1

    confirmer.on_status(status_frame(second, {0: ON, 1: ON}, push=True))
    assert confirmer.pending_count() == 0


def test_newer_command_supersedes_pending_one(confirmer, clock, sent):
    turn_on = write_command(2, ON)
    turn_off = write_command(2, OFF)
    send_tracked(confirmer, turn_on, 2)
    send_tracked(confirmer, turn_off, 2)

    assert confirmer.pending_count() == 1

    # The on-command's confirmation no longer satisfies anything...
    confirmer.on_status(status_frame(turn_on, {2: ON}))
    assert confirmer.pending_count() == 1

    # ...and a timeout resends the latest intent only.
    clock.advance(CONFIRM_TIMEOUT)
    confirmer.check_timeouts()
    assert sent == [turn_off]


def test_frames_for_other_devices_are_ignored(confirmer, sent):
    cmd = write_command(0, ON)
    other = write_command(0, OFF, device_id="ABCD5678")
    send_tracked(confirmer, cmd, 0)

    confirmer.on_status(status_frame(other, {0: OFF}, push=True))
    confirmer.on_status(status_frame(other, {0: ON}, push=True))

    assert sent == []
    assert confirmer.pending_count() == 1


def test_command_never_sent_expires_quietly(clock, sent):
    confirmer = CommandConfirmer(send=sent.append, clock=clock, unsent_expiry=60)
    cmd = write_command(0, ON)
    confirmer.track(cmd, 0)

    clock.advance(61)
    confirmer.check_timeouts()

    assert sent == []
    assert confirmer.pending_count() == 0


def test_malformed_command_is_not_tracked(confirmer):
    confirmer.track(b"", 0)

    assert confirmer.pending_count() == 0


def test_frame_before_command_left_queue_does_not_confirm(confirmer, clock, sent):
    cmd = write_command(1, ON)
    confirmer.track(cmd, 1)

    # A poll reply for a channel that already had the requested value: the
    # write has not reached the panel, so this says nothing about it.
    confirmer.on_status(status_frame(cmd, {1: ON}))
    confirmer.on_status(status_frame(cmd, {1: ON}, push=True))
    assert confirmer.pending_count() == 1

    confirmer.on_sent(cmd)
    clock.advance(CONFIRM_TIMEOUT)
    confirmer.check_timeouts()
    assert sent == [cmd]


def test_frame_between_resend_queued_and_sent_does_not_confirm(confirmer, clock, sent):
    cmd = write_command(1, ON)
    send_tracked(confirmer, cmd, 1)

    clock.advance(CONFIRM_TIMEOUT)
    confirmer.check_timeouts()
    assert sent == [cmd]

    # The resend is queued but has not left yet.
    confirmer.on_status(status_frame(cmd, {1: ON}))
    assert confirmer.pending_count() == 1

    confirmer.on_sent(cmd)
    confirmer.on_status(status_frame(cmd, {1: ON}))
    assert confirmer.pending_count() == 0


def send_tracked_expecting(confirmer, command, channel, expect):
    confirmer.track(command, channel, expect=expect)
    confirmer.on_sent(command)


def test_extra_expectations_confirm_only_when_all_channels_match(confirmer, sent):
    cmd = write_command(6, ON)
    send_tracked_expecting(confirmer, cmd, 6, {1: ON, 0: OFF, 2: OFF})

    confirmer.on_status(status_frame(cmd, {6: ON, 1: ON, 0: ON}))
    assert confirmer.pending_count() == 1
    confirmer.on_status(status_frame(cmd, {6: ON, 0: OFF}))
    assert confirmer.pending_count() == 1

    confirmer.on_status(status_frame(cmd, {6: ON, 1: ON}))
    assert confirmer.pending_count() == 0
    assert sent == []


def test_written_channel_already_matching_is_not_enough(confirmer, clock, sent):
    # The written channel was already in the requested state before the
    # write; another channel shows whether the write was applied.
    cmd = write_command(6, ON)
    send_tracked_expecting(confirmer, cmd, 6, {0: OFF})

    # A routine poll after the cloud dropped the write.
    confirmer.on_status(status_frame(cmd, {6: ON, 0: ON}))
    assert confirmer.pending_count() == 1
    assert sent == []

    clock.advance(CONFIRM_TIMEOUT)
    confirmer.check_timeouts()
    assert sent == [cmd]

    confirmer.on_sent(cmd)
    confirmer.on_status(status_frame(cmd, {6: ON, 0: OFF}, push=True))
    assert confirmer.pending_count() == 0


def test_push_without_full_expected_state_is_a_refusal(confirmer, sent):
    cmd = write_command(6, ON)
    send_tracked_expecting(confirmer, cmd, 6, {0: OFF})

    # The written channel matches, the other one does not: the panel
    # answered with its old state.
    confirmer.on_status(status_frame(cmd, {6: ON, 0: ON}, push=True))
    assert sent == [cmd]

    confirmer.on_sent(cmd)
    confirmer.on_status(status_frame(cmd, {6: ON, 0: ON}, push=True))
    assert sent == [cmd]
    assert confirmer.pending_count() == 0


def test_expectation_for_written_channel_must_agree_with_action(confirmer):
    cmd = write_command(6, ON)

    with pytest.raises(ValueError, match="contradicts"):
        confirmer.track(cmd, 6, expect={6: OFF})
    assert confirmer.pending_count() == 0

    confirmer.track(cmd, 6, expect={6: ON})
    assert confirmer.pending_count() == 1


def test_newer_command_replaces_extra_expectations(confirmer, sent):
    first = write_command(6, ON)
    second = write_command(6, ON)
    send_tracked_expecting(confirmer, first, 6, {0: OFF})
    send_tracked(confirmer, second, 6)

    assert confirmer.pending_count() == 1
    # Only the latest write's expectation (the written channel alone) applies.
    confirmer.on_status(status_frame(second, {6: ON, 0: ON}))
    assert confirmer.pending_count() == 0
