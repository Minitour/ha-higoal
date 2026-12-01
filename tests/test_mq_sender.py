"""Sender-thread hooks: on_sent after a socket write, on_tick while idle."""

import threading
from unittest.mock import MagicMock

from client.mq import Message, MessageBroker, MessageHandler


class RecordingHandler(MessageHandler):
    def __init__(self):
        self.sent = []
        self.sent_event = threading.Event()
        self.tick_event = threading.Event()

    def on_receive(self, message):
        pass

    def on_sent(self, message):
        self.sent.append(message)
        self.sent_event.set()

    def on_tick(self):
        self.tick_event.set()


def _connected_broker():
    broker = MessageBroker(api=MagicMock())
    broker.socket = MagicMock()
    broker.connected = True
    return broker


def test_on_sent_reports_written_message():
    broker = _connected_broker()
    handler = RecordingHandler()
    broker.add_message_handler(handler)
    try:
        message = Message(bytes(48))
        broker.send_message(message)

        assert handler.sent_event.wait(2)
        broker.socket.sendall.assert_called_once_with(message.data)
        assert handler.sent == [message]
    finally:
        broker.stop()


def test_on_sent_not_called_when_write_fails():
    broker = _connected_broker()
    broker.socket.sendall.side_effect = OSError("broken pipe")
    handler = RecordingHandler()
    broker.add_message_handler(handler)
    try:
        broker.send_message(Message(bytes(48)))

        assert not handler.sent_event.wait(0.3)
    finally:
        broker.stop()


def test_on_tick_runs_while_queue_is_idle():
    broker = _connected_broker()
    handler = RecordingHandler()
    broker.add_message_handler(handler)
    try:
        assert handler.tick_event.wait(2)
    finally:
        broker.stop()
