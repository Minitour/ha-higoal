# Higoal Home Assistant Integration

![GitHub Release](https://img.shields.io/github/v/release/Minitour/ha-higoal?style=flat-square)
![GitHub Stars](https://img.shields.io/github/stars/Minitour/ha-higoal?style=flat-square)
![GitHub Issues](https://img.shields.io/github/issues/Minitour/ha-higoal?style=flat-square)
[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

Unofficial integration, use at your own risk!

## Installation

1. Ensure that [HACS](https://hacs.xyz/) is installed.
2. Add this repository as a custom repository.
3. Search for and install the "Higoal" integration.
4. Restart Home Assistant.
5. Configure the `Higoal` integration.

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Minitour&repository=ha-higoal&category=Integration)

## Configuration

1. `Username` - Your Higoal account username.
2. `Password` - Your Higoal account password.

It is recommended that you create a dedicated username and password for HomeAssistant to use instead of your main
account's username and password. The reason for this is that the backend only allows for one active connection per user.

## Features

The integration uses a mix of both HTTP and TCP Socket based requests to interact with the backend to control the devices.
The structure of the integration is highly influenced by the Tuya integration. HTTP requests are used to log in and 
retrieve the list of devices, while the TCP socket is used to monitor any changes and send commands to the devices.

### Supported Entities

- **Switch**: Control supported Higoal switches.
- **Light**: Control dimmer-based lights.
- **Cover**: Open and close supported Higoal covers.
- **Select**: Timer presets on the PT boiler panel (see below).

## Tested Models

- **4B**
- **2B**
- **2R**
- **PT**

### PT boiler panel

The PT panel controls a boiler (water heater) with a power button, six timer
presets (15, 30, 45, 60, 90 and 120 minutes) and a "smart button" (the 3×3 dot
icon) used for scenes. Instead of one switch per channel, a PT panel is exposed
as three entities on its device:

- **`switch.<name>`**: boiler power. Turning it on runs the boiler with no time
  limit (it has no effect while a timer is running); turning it off stops the
  boiler and clears any running timer.
- **`select.<name>_timer`**: the running timer preset, in minutes. Selecting a
  preset starts it, powering the boiler on if needed; selecting a lower preset
  while a longer one runs restarts the countdown at that preset, just like
  pressing the button on the wall. The select shows no option when no timer is running (power off, or
  power on without a timer). As a timer counts down, the panel steps down
  through the presets and the select follows.
- **`switch.<name>_smart_button`**: the smart button. It toggles independently
  and does not affect the boiler or timer.

**Limitation:** the panel ignores remote requests to cancel a running timer,
so the select has no "off" option. To remove a timer, turn the power switch
off (and back on if you want the boiler to keep running without a timer).

The channel map (power = 1, smart button = 3, presets 15/30/45/60/90/120 = 6,
0, 2, 4, 7, 5) is fixed by the hardware and was verified on a PT panel.

**Upgrading:** the power switch keeps the unique ID of the channel switch it
replaces, so its entity ID and history are preserved. The old per-channel
switches for the six preset channels are removed from the entity registry
automatically.

## Notes

- This integration has been tested with the models listed above but may work with others.
- Use at your own risk, as this is an unofficial integration.
- Using the same credentials as in the app can result in interferences. Therefore, it is recommended to create an
  additional user and add it to your home and use its credentials instead.

## Repository

[GitHub - ha-higoal](https://github.com/Minitour/ha-higoal)

