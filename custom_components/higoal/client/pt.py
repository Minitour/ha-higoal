"""
PT boiler (water-heater) timer panel.

The PT panel's channels are not independent switches. Its face is laid out as::

    30     45   60
    15     FB   90
    power  SB  120

FB is the programming LED and is not a channel. The channel numbers behind the
other buttons are fixed by the hardware (the cloud reports empty names and an
unreliable ``buttonType`` for them), so they are hard-coded here:

* ``power`` (channel 1) turns the boiler on with no time limit, or off.
* Each preset turns the boiler on for that many minutes. The panel lights the
  power channel plus every preset up to the chosen one, like a bar gauge, and
  the lit presets count down over time. Pressing a lower preset while a
  longer timer runs restarts the countdown at that preset and turns the
  longer presets off.
* ``SB`` (channel 3) is an independent "smart button" toggle used for scenes.

The panel refuses a remote "preset off" and a redundant "power on" while a
timer runs, so the only way to clear a timer remotely is to power off.

A pressed preset is usually lit already (it is part of the gauge of any
longer running timer), so its own channel says nothing about whether the
press arrived. Writes are therefore confirmed against the whole gauge: see
the ``expect`` mappings below and CommandConfirmer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .device import Device, Entity

PT_MODEL = "PT"

POWER_CHANNEL = 1
SMART_BUTTON_CHANNEL = 3

# Timer preset (minutes) -> channel, ordered from shortest to longest.
PRESET_CHANNELS: dict[int, int] = {
    15: 6,
    30: 0,
    45: 2,
    60: 4,
    90: 7,
    120: 5,
}

PT_CHANNELS: tuple[int, ...] = tuple(
    sorted({POWER_CHANNEL, SMART_BUTTON_CHANNEL, *PRESET_CHANNELS.values()})
)

_STATUS_OFFSET = 18
_ON_VALUE = 0xFF
_OFF_VALUE = 0xF0


@dataclass(frozen=True)
class PtState:
    """Decoded state of a PT panel."""

    power: bool
    timer_minutes: int | None  # highest lit preset; None when no timer runs
    smart_button: bool

    @classmethod
    def from_status(cls, status: bytes) -> PtState:
        """Decode a device status response."""

        def lit(channel: int) -> bool:
            return status[_STATUS_OFFSET + channel] == _ON_VALUE

        power = lit(POWER_CHANNEL)
        timer_minutes = None
        if power:
            lit_presets = [
                minutes for minutes, ch in PRESET_CHANNELS.items() if lit(ch)
            ]
            timer_minutes = max(lit_presets, default=None)
        return cls(
            power=power,
            timer_minutes=timer_minutes,
            smart_button=lit(SMART_BUTTON_CHANNEL),
        )


def is_pt_model(model_name: str) -> bool:
    """Return True when the model name is the PT boiler panel."""
    return model_name == PT_MODEL


class PtPanel:
    """PT-specific view over a :class:`Device`."""

    def __init__(self, device: Device) -> None:
        """Wrap a device whose model is PT."""
        self.device = device

    @classmethod
    def for_device(cls, device: Device) -> PtPanel | None:
        """Return a PT view for the device, or None if it is not a PT panel."""
        if not is_pt_model(device.model_name):
            return None
        return cls(device)

    @property
    def name(self) -> str:
        """Device name, falling back to its id when blank."""
        return (self.device.name or "").strip() or self.device.id

    def _channel(self, channel: int) -> Entity:
        for entity in self.device.entities:
            if entity.id == channel:
                return entity
        msg = f"PT panel {self.device.id} has no channel {channel}"
        raise LookupError(msg)

    @property
    def power(self) -> Entity:
        """The power channel."""
        return self._channel(POWER_CHANNEL)

    @property
    def smart_button(self) -> Entity:
        """The smart button (SB) channel."""
        return self._channel(SMART_BUTTON_CHANNEL)

    def preset(self, minutes: int) -> Entity:
        """Return the channel for a timer preset."""
        if minutes not in PRESET_CHANNELS:
            msg = f"Unknown PT timer preset: {minutes}"
            raise ValueError(msg)
        return self._channel(PRESET_CHANNELS[minutes])

    @property
    def state(self) -> PtState | None:
        """Decoded state, or None before the first status response."""
        status = self.device.status
        if status is None:
            return None
        return PtState.from_status(status)

    def turn_power_on(self) -> None:
        """Power on with no time limit."""
        self.power.turn_on()

    def turn_power_off(self) -> None:
        """Power off; this also clears any running timer."""
        self.power.turn_off(expect=dict.fromkeys(PRESET_CHANNELS.values(), _OFF_VALUE))

    def start_timer(self, minutes: int) -> None:
        """
        Press a timer preset; the panel powers on if needed.

        The press is confirmed once the panel shows power on, this preset lit
        and every longer preset off. Shorter presets stay lit as part of the
        gauge but are not checked.
        """
        preset = self.preset(minutes)
        expect = {POWER_CHANNEL: _ON_VALUE}
        expect.update(
            (channel, _OFF_VALUE)
            for other, channel in PRESET_CHANNELS.items()
            if other > minutes
        )
        preset.turn_on(expect=expect)

    def set_smart_button(self, on: bool) -> None:  # noqa: FBT001
        """Switch the smart button on or off."""
        if on:
            self.smart_button.turn_on()
        else:
            self.smart_button.turn_off()
