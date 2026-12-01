"""Select platform for higoal (PT boiler timer)."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client.pt import PRESET_CHANNELS, PtPanel
from .const import HIGOAL_DISCOVERY_NEW, entity_unique_id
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
        """Add a timer select for each discovered PT panel."""
        entities: list[PtTimerSelect] = []
        for device_id in device_ids:
            higoal_device = hass_data.manager.device_map[device_id]
            panel = PtPanel.for_device(higoal_device)
            if panel is not None:
                entities.append(PtTimerSelect(panel))

        async_add_entities(entities)

    async_discover_device([*hass_data.manager.device_map])

    entry.async_on_unload(
        async_dispatcher_connect(hass, HIGOAL_DISCOVERY_NEW, async_discover_device)
    )


class PtTimerSelect(BaseHigoalEntity, SelectEntity):
    """Timer preset on a PT boiler panel.

    The current option is the highest lit preset, or None when no timer runs.
    There is deliberately no "off" option: the panel ignores a remote request
    to drop a running timer, so the only way to clear it is to power off.
    """

    _attr_icon = "mdi:timer-outline"
    _attr_options = [str(minutes) for minutes in PRESET_CHANNELS]

    def __init__(self, panel: PtPanel) -> None:
        super().__init__(panel.power)
        self.panel = panel
        self._attr_unique_id = entity_unique_id(panel.device.id, "timer")
        self._attr_name = f"{panel.name} timer"

    @property
    def current_option(self) -> str | None:
        """Return the running timer preset in minutes."""
        state = self.panel.state
        if state is None or state.timer_minutes is None:
            return None
        return str(state.timer_minutes)

    def select_option(self, option: str) -> None:
        """Press the matching preset; the panel powers on if needed."""
        self.panel.start_timer(int(option))
