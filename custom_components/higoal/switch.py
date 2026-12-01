"""Switch platform for higoal."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import device
from .client.pt import PtPanel
from .const import HIGOAL_DISCOVERY_NEW
from .data import HigoalConfigEntry
from .entity import BaseHigoalEntity


async def async_setup_entry(
        hass: HomeAssistant,
        entry: HigoalConfigEntry,
        async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    hass_data = entry.runtime_data

    @callback
    def async_discover_device(device_ids: list[str]) -> None:
        """Discover and add a discovered sensor."""
        entities: list[SwitchEntity] = []
        for device_id in device_ids:
            higoal_device = hass_data.manager.device_map[device_id]
            panel = PtPanel.for_device(higoal_device)
            if panel is not None:
                entities.extend(
                    [PtPowerSwitch(panel), PtSmartButtonSwitch(panel)]
                )
                continue
            for entity in higoal_device.entities:
                if entity.type != device.TYPE_SWITCH:
                    continue
                entities.append(HigoalSwitch(entity))

        async_add_entities(entities)

    async_discover_device([*hass_data.manager.device_map])

    entry.async_on_unload(
        async_dispatcher_connect(hass, HIGOAL_DISCOVERY_NEW, async_discover_device)
    )


class HigoalSwitch(BaseHigoalEntity, SwitchEntity):
    """higoal switch class."""

    @property
    def is_on(self) -> bool:
        """Return true if the switch is on."""
        return self.entity.is_turned_on()

    def turn_on(self, **kwargs: Any) -> None:
        self.entity.turn_on()

    def turn_off(self, **kwargs: Any) -> None:
        self.entity.turn_off()


class PtPowerSwitch(BaseHigoalEntity, SwitchEntity):
    """Boiler power on a PT timer panel.

    Keeps the unique_id of the generic channel switch it replaces, so the
    entity_id and history carry over.
    """

    _attr_icon = "mdi:water-boiler"

    def __init__(self, panel: PtPanel) -> None:
        super().__init__(panel.power)
        self.panel = panel
        self._attr_name = panel.name

    @property
    def is_on(self) -> bool | None:
        """Return true if the boiler is powered (with or without a timer)."""
        state = self.panel.state
        return None if state is None else state.power

    def turn_on(self, **kwargs: Any) -> None:
        """Power on with no time limit."""
        self.panel.turn_power_on()

    def turn_off(self, **kwargs: Any) -> None:
        """Power off, which also clears a running timer."""
        self.panel.turn_power_off()


class PtSmartButtonSwitch(BaseHigoalEntity, SwitchEntity):
    """The smart button (SB) on a PT timer panel."""

    _attr_icon = "mdi:dots-grid"

    def __init__(self, panel: PtPanel) -> None:
        super().__init__(panel.smart_button)
        self.panel = panel
        self._attr_name = f"{panel.name} smart button"

    @property
    def is_on(self) -> bool | None:
        """Return true if the smart button is on."""
        state = self.panel.state
        return None if state is None else state.smart_button

    def turn_on(self, **kwargs: Any) -> None:
        """Switch the smart button on."""
        self.panel.set_smart_button(True)

    def turn_off(self, **kwargs: Any) -> None:
        """Switch the smart button off."""
        self.panel.set_smart_button(False)
