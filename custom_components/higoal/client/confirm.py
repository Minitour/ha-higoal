"""Confirm-and-resend for switch write commands.

The Higoal cloud occasionally drops a write command silently: no reply
arrives and the panel keeps its old state, so Home Assistant and the panel
disagree until something else changes. Resending the identical command
later works. Panels can also refuse a write transiently, answering with an
unsolicited status push (byte 7 = 0x02) that shows the channel unchanged.

CommandConfirmer records, per (device, channel), the status byte a write
should produce and watches incoming status frames for it:

- a status frame (poll reply or push) received after the command left the
  socket, showing every expected byte, confirms the command;
- no confirmation within CONFIRM_TIMEOUT seconds of the command leaving the
  socket triggers a resend, up to MAX_RESENDS times;
- a push that does not show the full expected state counts as a refusal;
  the first refusal gets one resend, a second one ends the attempt.

A write can also carry the status bytes other channels should show once it
has been applied. This is for writes whose own channel may already be in
the requested state, e.g. panels where pressing a button changes other
channels: the written channel alone would then be confirmed by any frame.
With extra expectations, every listed channel has to match.

A newer command for the same channel replaces the pending one. All
methods are thread-safe and never block on I/O: resends go through the
caller-provided ``send`` callable, which is expected to enqueue.
"""

import logging
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# Seconds to wait for a confirming status frame after a command is sent.
CONFIRM_TIMEOUT = 5.0
# Resends allowed per command, whatever triggered them.
MAX_RESENDS = 2
# Of those, how many may follow a refusal push.
MAX_REFUSAL_RESENDS = 1
# A command still waiting in the send queue after this long (e.g. the
# connection dropped before it left) is forgotten.
UNSENT_EXPIRY = 60.0

FRAME_SIZE = 48
FRAME_TYPE_INDEX = 7
FRAME_TYPE_PUSH = 0x02
DEVICE_ID_SLICE = slice(9, 13)
STATUS_OFFSET = 18


@dataclass
class _Expectation:
    command: bytes
    device_identifier: tuple
    channel: int
    # Channel -> status byte; the written channel's action byte plus any
    # extra channels the caller asked for.
    expected: dict[int, int]
    label: str
    queued_at: float
    sent_at: Optional[float] = None
    resends: int = 0
    refusals: int = 0


class CommandConfirmer:
    """Tracks switch commands until the panel reports the requested state."""

    def __init__(
        self,
        send: Callable[[bytes], object],
        clock: Callable[[], float] = time.monotonic,
        timeout: float = CONFIRM_TIMEOUT,
        max_resends: int = MAX_RESENDS,
        max_refusal_resends: int = MAX_REFUSAL_RESENDS,
        unsent_expiry: float = UNSENT_EXPIRY,
    ):
        self._send = send
        self._clock = clock
        self._timeout = timeout
        self._max_resends = max_resends
        self._max_refusal_resends = max_refusal_resends
        self._unsent_expiry = unsent_expiry
        self._pending: dict[tuple, _Expectation] = {}
        self._lock = threading.Lock()

    def track(
        self,
        command: bytes,
        channel: int,
        label: Optional[str] = None,
        expect: Optional[Mapping[int, int]] = None,
    ) -> None:
        """Expect ``command``'s action byte to show up as ``channel``'s status.

        ``expect`` optionally maps other channels to the status byte each
        should show once the command is applied; the command only counts as
        confirmed when a frame shows all of them. An entry for ``channel``
        itself must agree with the command's action byte.

        Call before the command is queued, so its on_sent() cannot be missed.
        """
        if len(command) != FRAME_SIZE:
            return
        expected = {channel: command[STATUS_OFFSET + channel]}
        for other, value in (expect or {}).items():
            if other == channel and value != expected[channel]:
                msg = (
                    f"expected status 0x{value:02x} for channel {channel + 1} "
                    f"contradicts the command's action byte 0x{expected[channel]:02x}"
                )
                raise ValueError(msg)
            expected[other] = value
        identifier = tuple(command[DEVICE_ID_SLICE])
        expectation = _Expectation(
            command=bytes(command),
            device_identifier=identifier,
            channel=channel,
            expected=expected,
            label=label or f"device {bytes(identifier).hex()} channel {channel + 1}",
            queued_at=self._clock(),
        )
        with self._lock:
            self._pending[(identifier, channel)] = expectation

    def on_sent(self, command: bytes) -> None:
        """Start the confirmation clock for a tracked command that just left."""
        now = self._clock()
        with self._lock:
            for expectation in self._pending.values():
                if expectation.sent_at is None and expectation.command == command:
                    expectation.sent_at = now

    def on_status(self, frame: bytes) -> None:
        """Check a status frame (poll reply or push) against pending commands."""
        if len(frame) != FRAME_SIZE:
            return
        identifier = tuple(frame[DEVICE_ID_SLICE])
        is_push = frame[FRAME_TYPE_INDEX] == FRAME_TYPE_PUSH
        resend = []
        with self._lock:
            # A command still queued (or queued for a resend) cannot have
            # been applied yet: a frame showing its expected state is old
            # news, e.g. a poll reply for a channel that already had the
            # requested value. Only frames after on_sent() count, as answers
            # and as refusals.
            mine = [
                (key, exp)
                for key, exp in self._pending.items()
                if exp.device_identifier == identifier and exp.sent_at is not None
            ]
            confirmed_any = False
            unconfirmed = []
            for key, exp in mine:
                if _matches(frame, exp.expected):
                    del self._pending[key]
                    confirmed_any = True
                    logger.debug("Confirmed %s", exp.label)
                else:
                    unconfirmed.append((key, exp))

            # A push that confirms one command is that command's answer, not
            # a refusal of the others still in flight on the same panel.
            if not is_push or confirmed_any:
                return

            for key, exp in unconfirmed:
                exp.refusals += 1
                if (
                    exp.refusals <= self._max_refusal_resends
                    and exp.resends < self._max_resends
                ):
                    logger.debug("%s refused by the panel, resending", exp.label)
                    self._prepare_resend(exp)
                    resend.append(exp.command)
                else:
                    del self._pending[key]
                    logger.info(
                        "%s: panel refused the command %d times, giving up",
                        exp.label,
                        exp.refusals,
                    )
        for command in resend:
            self._send(command)

    def check_timeouts(self) -> None:
        """Resend commands whose confirmation is overdue; give up when out of resends."""
        now = self._clock()
        resend = []
        with self._lock:
            for key, exp in list(self._pending.items()):
                if exp.sent_at is None:
                    if now - exp.queued_at >= self._unsent_expiry:
                        del self._pending[key]
                        logger.debug("%s was never sent, forgetting it", exp.label)
                    continue
                if now - exp.sent_at < self._timeout:
                    continue
                if exp.resends < self._max_resends:
                    logger.debug("%s not confirmed in time, resending", exp.label)
                    self._prepare_resend(exp)
                    resend.append(exp.command)
                else:
                    del self._pending[key]
                    logger.warning(
                        "%s: panel did not confirm the command after %d resends, giving up",
                        exp.label,
                        exp.resends,
                    )
        for command in resend:
            self._send(command)

    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending)

    def _prepare_resend(self, exp: _Expectation) -> None:
        exp.resends += 1
        exp.sent_at = None
        exp.queued_at = self._clock()


def _matches(frame: bytes, expected: Mapping[int, int]) -> bool:
    return all(
        frame[STATUS_OFFSET + channel] == value for channel, value in expected.items()
    )
