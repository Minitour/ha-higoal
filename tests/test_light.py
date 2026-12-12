"""Tests for the dimmer light entity."""

# ruff: noqa: ANN001, ANN201, D103, INP001, S101

from __future__ import annotations

import enum
import importlib
import sys
import types
from pathlib import Path

import pytest
from conftest import make_device_dict

PACKAGE = "_higoal_light_test"
COMPONENT_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "higoal"
DIMMER_ID = 0


def _module(monkeypatch, name, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    monkeypatch.setitem(sys.modules, name, module)
    return module


@pytest.fixture
def light_module(monkeypatch):
    """Load light.py against minimal Home Assistant stubs."""

    class HomeAssistantEntity:
        pass

    class LightEntity(HomeAssistantEntity):
        pass

    class ColorMode(enum.StrEnum):
        BRIGHTNESS = "brightness"

    _module(monkeypatch, "homeassistant")
    _module(monkeypatch, "homeassistant.components")
    _module(
        monkeypatch,
        "homeassistant.components.light",
        LightEntity=LightEntity,
        ATTR_BRIGHTNESS="brightness",
        ColorMode=ColorMode,
    )
    _module(monkeypatch, "homeassistant.core", HomeAssistant=object, callback=lambda f: f)
    _module(monkeypatch, "homeassistant.helpers")
    _module(
        monkeypatch,
        "homeassistant.helpers.dispatcher",
        async_dispatcher_connect=lambda *args, **kwargs: None,
    )
    _module(monkeypatch, "homeassistant.helpers.entity", Entity=HomeAssistantEntity)
    _module(
        monkeypatch,
        "homeassistant.helpers.entity_platform",
        AddConfigEntryEntitiesCallback=object,
    )
    package = _module(monkeypatch, PACKAGE)
    package.__path__ = [str(COMPONENT_PATH)]

    for name in list(sys.modules):
        if name.startswith(f"{PACKAGE}."):
            monkeypatch.delitem(sys.modules, name)
    return importlib.import_module(f"{PACKAGE}.light")


@pytest.fixture
def dimmer(light_module, manager):
    data = make_device_dict(button_names="Dimmer", button_types="2")
    device = light_module.device.Device.init_from(data, manager)
    return light_module.HigoalLight(device.entities[DIMMER_ID])


def _sent_level(manager):
    return manager.sent_commands[-1][18 + DIMMER_ID + 16]


@pytest.mark.parametrize(
    ("brightness", "level"),
    [(1, 0), (64, 25), (128, 50), (191, 74), (254, 99), (255, 100)],
)
def test_turn_on_with_brightness_sends_scaled_level(dimmer, manager, brightness, level):
    dimmer.turn_on(brightness=brightness)

    assert _sent_level(manager) == level


def test_turn_on_without_brightness_uses_plain_on(dimmer, manager):
    dimmer.turn_on()

    assert len(manager.sent_commands) == 1
    assert manager.sent_commands[0][18 + DIMMER_ID + 16] == 0
