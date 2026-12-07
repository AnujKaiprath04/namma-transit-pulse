"""Where simulated positions go: Kafka in the stack, stdout or memory for demos and tests.

Why: keying every record by `vehicle_id` sends all of one bus's positions to the same
partition, so the streaming job sees each bus in order (needed for speed and stall logic).
The `Sink` protocol keeps the engine testable without a broker.
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable
from typing import Any, Protocol

log = logging.getLogger(__name__)


class Sink(Protocol):
    def send(self, key: str, value: dict[str, Any]) -> None: ...
    def flush(self) -> None: ...


class MemorySink:
    """Collects messages in a list (tests)."""

    def __init__(self) -> None:
        self.messages: list[tuple[str, dict[str, Any]]] = []

    def send(self, key: str, value: dict[str, Any]) -> None:
        self.messages.append((key, value))

    def flush(self) -> None:
        return None


class StdoutSink:
    """Prints JSON lines (``--dry-run``)."""

    def send(self, key: str, value: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(value, separators=(",", ":")) + "\n")

    def flush(self) -> None:
        sys.stdout.flush()


class KafkaSink:
    """Kafka producer tuned for many small messages with idempotent delivery."""

    def __init__(self, bootstrap_servers: str, topic: str) -> None:
        from confluent_kafka import Producer

        self.topic = topic
        self.errors = 0
        self._producer = Producer(
            {
                "bootstrap.servers": bootstrap_servers,
                "enable.idempotence": True,
                "linger.ms": 50,
                "compression.type": "zstd",
                "client.id": "bmtc-gps-simulator",
            }
        )

    def _on_delivery(self, err: Any, _msg: Any) -> None:
        if err is not None:
            self.errors += 1
            if self.errors <= 10 or self.errors % 1000 == 0:
                log.error("Delivery failed (%d so far): %s", self.errors, err)

    def send(self, key: str, value: dict[str, Any]) -> None:
        payload = json.dumps(value, separators=(",", ":")).encode()
        while True:
            try:
                self._producer.produce(
                    self.topic, key=key.encode(), value=payload, on_delivery=self._on_delivery
                )
                break
            except BufferError:
                self._producer.poll(0.5)  # local queue full: wait for deliveries
        self._producer.poll(0)

    def flush(self) -> None:
        self._producer.flush(10)


class KafkaControlSource:
    """Non-blocking reader of the compacted control topic (replays it from the start)."""

    def __init__(self, bootstrap_servers: str, topic: str, group_id: str) -> None:
        from confluent_kafka import Consumer

        self._consumer = Consumer(
            {
                "bootstrap.servers": bootstrap_servers,
                "group.id": group_id,
                "auto.offset.reset": "earliest",
                "enable.auto.commit": False,  # always replay: latest value per key wins
            }
        )
        self._consumer.subscribe([topic])

    def poll(self, handler: Callable[[bytes | None, bytes | None], object]) -> int:
        """Apply every message currently available; returns how many were read."""
        count = 0
        while True:
            msg = self._consumer.poll(0)
            if msg is None:
                return count
            if msg.error():
                log.warning("Control topic error: %s", msg.error())
                continue
            handler(msg.key(), msg.value())
            count += 1

    def close(self) -> None:
        self._consumer.close()
