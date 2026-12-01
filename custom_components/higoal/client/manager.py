import abc
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

import requests
from requests.exceptions import ConnectionError, RequestException

from .mq import MessageBroker, Message, MessageHandler
from .api import Api
from .confirm import CommandConfirmer
from .device import DeviceRepository

logger = logging.getLogger(__name__)


@dataclass
class OfflineDevice:
    device: 'Device'
    last_update: datetime


type UnknownDevice = object()


class EntityListener(abc.ABC):
    """Entity Listener - Used to receive messages from broker."""

    @abc.abstractmethod
    def on_entity_changed(self, entity: 'Entity'):
        """Called when an entity is changed."""
        pass

    @abc.abstractmethod
    def on_device_added(self, device: 'Device'):
        pass

    @abc.abstractmethod
    def on_device_removed(self, device: 'Device'):
        pass


class Manager(MessageHandler):
    def __init__(self,
                 domain: str = "server.higoal.net",
                 port: int = 8143,
                 version: str = "V3.21.1",
                 username: str = None,
                 password: str = None,
                 entity_listener: EntityListener = None,
                 session: requests.Session = None):
        self.domain = domain
        self.api = Api(domain=domain, port=port, version=version, username=username, password=password, session=session)
        self.mq = None
        self.device_repository = DeviceRepository(self)
        self.device_map = {}
        self.entity_listener = entity_listener
        self.offline_devices = {}
        # Rate-limit offline-device re-polling. Without this, every received
        # message triggers a status query for every offline device, which on
        # boot (when all devices start offline) creates a self-inflicted
        # send-buffer storm that the cloud cannot keep up with.
        self._offline_check_interval = timedelta(seconds=30)
        self._last_offline_check = datetime.now() - self._offline_check_interval
        # Switch writes are tracked until a status frame shows the requested
        # state, and resent if the cloud drops or the panel refuses them.
        self.confirmer = CommandConfirmer(send=self.send_command)

    def get_devices(self):
        self.api.sign_in()
        devices = self.device_repository.get_devices()
        full_set = {device.identifier: device for device in devices}

        new_devices = []
        deleted_devices = []
        for device in full_set.values():
            if device.identifier in self.device_map:
                continue
            self.device_map[device.identifier] = device
            new_devices.append(device)
            # assume newly discovered devices are offline by default
            self.offline_devices[device.identifier] = OfflineDevice(device=device, last_update=datetime.now())

        # check for deleted devices
        for device_id, device in self.device_map.items():
            if device is UnknownDevice:
                continue
            if device_id not in full_set:
                # device has been removed
                deleted_devices.append(device)

        for device in deleted_devices:
            del self.device_map[device.identifier]

        return new_devices, deleted_devices

    def refresh(self):
        if self.mq is not None:
            self.mq.stop()
            self.mq = None

        self.api.sign_in()

        sharing_mq = MessageBroker(api=self.api, host=self.domain, port=17670)
        sharing_mq.add_message_handler(self)
        sharing_mq.connect()
        self.mq = sharing_mq

        for device in list(self.device_map.values()):
            if device is UnknownDevice:
                continue
            self.send_command(device.status_command())

    def check_offline_devices(self):
        # Poll every device every cycle, not just the ones currently marked
        # offline. Devices whose entities all report non-zero status bytes
        # get dropped from self.offline_devices and would otherwise stop
        # receiving polls entirely — leaving HA showing stale state with no
        # way to learn about state changes made from the physical panel.
        # The sender thread already paces individual sends; the 30 s gate
        # below is the cycle interval.
        now = datetime.now()
        if now - self._last_offline_check < self._offline_check_interval:
            return
        self._last_offline_check = now
        for device in self.device_map.values():
            if device is UnknownDevice:
                continue
            self.send_command(device.status_command())

    def on_receive(self, message: Message):
        self.check_offline_devices()

        if message.is_announce:
            # The panel's cloud session just (re)connected; its last real
            # status may predate the announce, so ask for a fresh one.
            device = self.device_map.get(message.device_identifier)
            if device is not None and device is not UnknownDevice:
                self.send_command(device.status_command())
            return

        if not message.is_status:
            return

        device = self.device_map.get(message.device_identifier)

        if device is UnknownDevice:
            return

        if device is None:
            self.device_map[message.device_identifier] = UnknownDevice
            # Got update on a device which we don't have.
            # This could indicate a new device being added.
            try:
                new_devices, deleted_devices = self.get_devices()
                for device in new_devices:
                    self.entity_listener.on_device_added(device)
                for device in deleted_devices:
                    self.entity_listener.on_device_removed(device)

                if new_devices:
                    # try again
                    return self.on_receive(message)
            except (ConnectionError, RequestException) as e:
                logger.warning(
                    "Failed to fetch device list due to connection error: %s. "
                    "Will retry on next message.",
                    e
                )
                # Don't remove UnknownDevice marker so we can retry later
                return
            except Exception as e:
                logger.error("Unexpected error while fetching device list: %s", e, exc_info=True)
                return
            # do nothing
            return

        self.confirmer.on_status(message.data)

        # remove checksum info
        data = list(message.data)
        data[2] = 0
        data[3] = 0
        data[4] = 0
        data[-1] = 0
        data[-2] = 0

        changed_entities = device.set_current_status_response(bytes(data))
        for entity in changed_entities:
            self.entity_listener.on_entity_changed(entity)

        # if one of the entities is offline
        if device.offline:
            self.offline_devices[device.identifier] = OfflineDevice(device=device, last_update=datetime.now())
        elif device.identifier in self.offline_devices:
            del self.offline_devices[device.identifier]

    def on_sent(self, message: Message):
        self.confirmer.on_sent(message.data)

    def on_tick(self):
        self.confirmer.check_timeouts()

    def send_command(
        self,
        data: bytes,
        confirm_channel: int | None = None,
        expect: Mapping[int, int] | None = None,
    ) -> bool:
        """Queue a command for the panel.

        With confirm_channel set, the command is a write whose action byte
        should show up as that channel's status; it is resent if no status
        frame confirms it (see CommandConfirmer).

        ``expect`` adds the status bytes other channels should show once the
        write is applied, as {channel: byte}; a status frame confirms the
        write only if it shows all of them. Use it for writes whose own
        channel may already be in the requested state, e.g. panels where
        pressing a button changes other channels. It requires
        confirm_channel.
        """
        if expect and confirm_channel is None:
            msg = "expect requires confirm_channel"
            raise ValueError(msg)
        if not self.mq:
            return False
        if confirm_channel is not None:
            self.confirmer.track(
                data,
                confirm_channel,
                self._channel_label(data, confirm_channel),
                expect=expect,
            )
        return self.mq.send_message(Message(data))

    def _channel_label(self, data: bytes, channel: int) -> str:
        device = self.device_map.get(tuple(data[9:13]))
        if device is None or device is UnknownDevice:
            return f"Device {bytes(data[9:13]).hex()} channel {channel + 1}"
        return f"{device.name} ({device.id}) channel {channel + 1}"
