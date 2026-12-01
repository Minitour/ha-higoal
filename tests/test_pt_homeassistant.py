"""Home Assistant entity tests for the PT boiler timer panel."""

# ruff: noqa: ANN001, ANN201, ARG005, D103, INP001, S101, SLF001

from __future__ import annotations

import asyncio
import enum
import importlib
import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import (
    PT_BUTTON_TYPES,
    build_pt_status,
    build_status_response,
    make_device_dict,
)

PACKAGE = "_higoal_pt_test"
COMPONENT_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "higoal"
DEVICE_ID = "ABCD1234"


def _module(monkeypatch, name, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    monkeypatch.setitem(sys.modules, name, module)
    return module


@pytest.fixture
def ha(monkeypatch):
    """Load the integration package against minimal Home Assistant stubs."""

    class Platform(enum.StrEnum):
        SWITCH = "switch"
        LIGHT = "light"
        COVER = "cover"
        SELECT = "select"

    class HomeAssistantEntity:
        pass

    class SwitchEntity(HomeAssistantEntity):
        pass

    class SelectEntity(HomeAssistantEntity):
        pass

    _module(monkeypatch, "homeassistant")
    _module(
        monkeypatch,
        "homeassistant.const",
        CONF_PASSWORD="password",
        CONF_USERNAME="username",
        Platform=Platform,
    )
    _module(
        monkeypatch,
        "homeassistant.core",
        HomeAssistant=object,
        callback=lambda func: func,
    )
    _module(
        monkeypatch,
        "homeassistant.exceptions",
        ConfigEntryNotReady=type("ConfigEntryNotReady", (Exception,), {}),
    )
    helpers = _module(monkeypatch, "homeassistant.helpers")
    helpers.device_registry = _module(
        monkeypatch,
        "homeassistant.helpers.device_registry",
        async_get=lambda hass: SimpleNamespace(async_get_device=lambda **kw: None),
        DeviceEntry=object,
    )
    helpers.entity_registry = _module(
        monkeypatch,
        "homeassistant.helpers.entity_registry",
        async_get=lambda hass: hass.entity_registry,
    )
    _module(
        monkeypatch,
        "homeassistant.helpers.dispatcher",
        async_dispatcher_connect=lambda *args, **kwargs: None,
        dispatcher_send=lambda *args, **kwargs: None,
    )
    _module(monkeypatch, "homeassistant.helpers.entity", Entity=HomeAssistantEntity)
    _module(
        monkeypatch,
        "homeassistant.helpers.entity_platform",
        AddConfigEntryEntitiesCallback=object,
    )
    _module(monkeypatch, "homeassistant.components")
    _module(monkeypatch, "homeassistant.components.switch", SwitchEntity=SwitchEntity)
    _module(monkeypatch, "homeassistant.components.select", SelectEntity=SelectEntity)
    _module(
        monkeypatch,
        "homeassistant.components.diagnostics",
        async_redact_data=lambda data, keys: {
            k: ("**REDACTED**" if k in keys else v) for k, v in data.items()
        },
    )

    for name in [m for m in sys.modules if m.startswith(PACKAGE)]:
        monkeypatch.delitem(sys.modules, name)
    spec = importlib.util.spec_from_file_location(
        PACKAGE,
        COMPONENT_PATH / "__init__.py",
        submodule_search_locations=[str(COMPONENT_PATH)],
    )
    package = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, PACKAGE, package)
    spec.loader.exec_module(package)

    return SimpleNamespace(
        package=package,
        device=importlib.import_module(f"{PACKAGE}.client.device"),
        switch=importlib.import_module(f"{PACKAGE}.switch"),
        select=importlib.import_module(f"{PACKAGE}.select"),
        diagnostics=importlib.import_module(f"{PACKAGE}.diagnostics"),
    )


def make_pt_device(ha, manager, name="Boiler"):
    data = make_device_dict(
        device_id=DEVICE_ID,
        device_type=3,
        name=name,
        button_names=";;;;;;;",
        button_types=PT_BUTTON_TYPES,
    )
    return ha.device.Device.init_from(data, manager)


def make_4b_device(ha, manager):
    data = make_device_dict(
        device_id="WXYZ5678",
        button_names="Living Room;Hall;Blinds Up;",
        button_types="1,1,3,3",
    )
    return ha.device.Device.init_from(data, manager)


def setup_platform(module, *devices):
    added = []
    entry = SimpleNamespace(
        runtime_data=SimpleNamespace(
            manager=SimpleNamespace(device_map={d.identifier: d for d in devices})
        ),
        async_on_unload=lambda unsub: None,
    )
    asyncio.run(module.async_setup_entry(None, entry, added.extend))
    return added


class TestPlatformSetup:
    def test_pt_device_gets_power_and_smart_button_switches(self, ha, manager):
        entities = setup_platform(ha.switch, make_pt_device(ha, manager))

        assert [(type(e).__name__, e._attr_unique_id, e._attr_name) for e in entities] == [
            ("PtPowerSwitch", f"higoal:{DEVICE_ID}:1", "Boiler"),
            ("PtSmartButtonSwitch", f"higoal:{DEVICE_ID}:3", "Boiler smart button"),
        ]

    def test_pt_device_gets_timer_select(self, ha, manager):
        entities = setup_platform(ha.select, make_pt_device(ha, manager))

        assert len(entities) == 1
        select = entities[0]
        assert select._attr_unique_id == f"higoal:{DEVICE_ID}:timer"
        assert select._attr_name == "Boiler timer"
        assert select._attr_options == ["15", "30", "45", "60", "90", "120"]

    def test_non_pt_device_keeps_generic_switches(self, ha, manager):
        device = make_4b_device(ha, manager)

        switches = setup_platform(ha.switch, device)
        selects = setup_platform(ha.select, device)

        assert [type(e).__name__ for e in switches] == ["HigoalSwitch", "HigoalSwitch"]
        assert [e._attr_unique_id for e in switches] == [
            "higoal:WXYZ5678:0",
            "higoal:WXYZ5678:1",
        ]
        assert [e._attr_name for e in switches] == ["Living Room", "Hall"]
        assert selects == []

    def test_mixed_devices(self, ha, manager):
        pt = make_pt_device(ha, manager)
        four_b = make_4b_device(ha, manager)

        switches = setup_platform(ha.switch, pt, four_b)

        assert [e._attr_unique_id for e in switches] == [
            f"higoal:{DEVICE_ID}:1",
            f"higoal:{DEVICE_ID}:3",
            "higoal:WXYZ5678:0",
            "higoal:WXYZ5678:1",
        ]

    def test_select_platform_registered(self, ha):
        assert "select" in ha.package.PLATFORMS


class TestPtEntities:
    @pytest.fixture
    def entities(self, ha, manager):
        device = make_pt_device(ha, manager)
        power, smart_button = setup_platform(ha.switch, device)
        (timer,) = setup_platform(ha.select, device)
        return SimpleNamespace(
            device=device, power=power, smart_button=smart_button, timer=timer
        )

    def test_unknown_before_first_status(self, entities, manager):
        assert entities.power.is_on is None
        assert entities.smart_button.is_on is None
        assert entities.timer.current_option is None
        assert entities.power.available is True
        assert manager.sent_commands == []

    @pytest.mark.parametrize(
        ("channels", "power", "timer", "smart_button"),
        [
            ("f0f0f0f0f0f0f0f0", False, None, False),
            ("f0fff0f0f0f0f0f0", True, None, False),
            ("f0fff0f0f0f0fff0", True, "15", False),
            ("fffffff0f0f0fff0", True, "45", False),
            ("fffffff0ffffffff", True, "120", False),
            ("fffffffffff0ffff", True, "90", True),
        ],
    )
    def test_state_from_status(self, entities, channels, power, timer, smart_button):
        entities.device.set_current_status_response(build_pt_status(channels))

        assert entities.power.is_on is power
        assert entities.timer.current_option == timer
        assert entities.smart_button.is_on is smart_button

    def test_unavailable_when_offline(self, entities):
        entities.device.set_current_status_response(build_status_response({}))

        assert entities.power.available is False
        assert entities.timer.available is False
        assert entities.smart_button.available is False

    def _sent_channels(self, manager):
        return [bytes(cmd[18:26]) for cmd in manager.sent_commands]

    def test_power_switch_commands(self, entities, manager):
        entities.power.turn_on()
        entities.power.turn_off()

        assert self._sent_channels(manager) == [
            bytes([0, 0xFF, 0, 0, 0, 0, 0, 0]),
            bytes([0, 0xF0, 0, 0, 0, 0, 0, 0]),
        ]

    def test_smart_button_commands(self, entities, manager):
        entities.smart_button.turn_on()
        entities.smart_button.turn_off()

        assert self._sent_channels(manager) == [
            bytes([0, 0, 0, 0xFF, 0, 0, 0, 0]),
            bytes([0, 0, 0, 0xF0, 0, 0, 0, 0]),
        ]

    def test_select_option_presses_preset(self, entities, manager):
        entities.timer.select_option("45")
        entities.timer.select_option("120")

        assert self._sent_channels(manager) == [
            bytes([0, 0, 0xFF, 0, 0, 0, 0, 0]),
            bytes([0, 0, 0, 0, 0, 0xFF, 0, 0]),
        ]


class FakeEntityRegistry:
    def __init__(self, unique_ids):
        self.entries = {
            ("switch", "higoal", unique_id): f"switch.{unique_id.replace(':', '_')}"
            for unique_id in unique_ids
        }
        self.removed = []

    def async_get_entity_id(self, domain, platform, unique_id):
        return self.entries.get((domain, platform, unique_id))

    def async_remove(self, entity_id):
        self.removed.append(entity_id)
        self.entries = {k: v for k, v in self.entries.items() if v != entity_id}


class TestOrphanCleanup:
    def test_removes_preset_switches_for_pt_device(self, ha, manager):
        device = make_pt_device(ha, manager)
        registry = FakeEntityRegistry(f"higoal:{DEVICE_ID}:{ch}" for ch in range(8))
        hass = SimpleNamespace(entity_registry=registry)

        ha.package.async_remove_pt_orphan_entities(hass, device)

        remaining = sorted(uid for (_, _, uid) in registry.entries)
        assert remaining == [f"higoal:{DEVICE_ID}:1", f"higoal:{DEVICE_ID}:3"]
        assert len(registry.removed) == 6

    def test_leaves_non_pt_device_untouched(self, ha, manager):
        device = make_4b_device(ha, manager)
        registry = FakeEntityRegistry(f"higoal:WXYZ5678:{ch}" for ch in range(8))
        hass = SimpleNamespace(entity_registry=registry)

        ha.package.async_remove_pt_orphan_entities(hass, device)

        assert registry.removed == []
        assert len(registry.entries) == 8

    def test_fresh_install_is_a_no_op(self, ha, manager):
        registry = FakeEntityRegistry([])
        hass = SimpleNamespace(entity_registry=registry)

        ha.package.async_remove_pt_orphan_entities(hass, make_pt_device(ha, manager))

        assert registry.removed == []


HASS = SimpleNamespace(entity_registry=FakeEntityRegistry([]))


class TestDiagnostics:
    def test_pt_state_included(self, ha, manager):
        device = make_pt_device(ha, manager)
        device.set_current_status_response(build_pt_status("fffffffffff0ffff"))

        data = ha.diagnostics._device_as_dict(HASS, device)

        assert data["pt"] == {"power": True, "timer_minutes": 90, "smart_button": True}

    def test_pt_state_none_before_status(self, ha, manager):
        data = ha.diagnostics._device_as_dict(HASS, make_pt_device(ha, manager))

        assert data["pt"] is None

    def test_non_pt_device_has_no_pt_block(self, ha, manager):
        data = ha.diagnostics._device_as_dict(HASS, make_4b_device(ha, manager))

        assert "pt" not in data
