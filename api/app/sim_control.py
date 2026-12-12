"""What-if controls: publish to, and follow, the simulator's control topic.

Why Kafka and not an HTTP call to the simulator: the simulator already reads the compacted
topic `bmtc.sim_control` (one key per control), so the API only produces a message. The topic
also *is* the current state: this module tails it in a background thread so `/whatif` and the
WebSocket can show what is in force, even after an API or simulator restart.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

log = logging.getLogger(__name__)


@dataclass
class Conditions:
    """Latest value of each control key (mirrors simulator.control.Conditions)."""

    rain_mm_per_h: float = 0.0
    speedup: float = 1.0
    paused: bool = False
    last_breakdown: dict[str, Any] | None = None
    updated_at: float | None = None

    def apply(self, key: str, value: dict[str, Any]) -> None:
        if key == "rain":
            self.rain_mm_per_h = float(value.get("rain_mm_per_h", 0.0))
        elif key == "speedup":
            self.speedup = float(value.get("speedup", 1.0))
        elif key == "paused":
            self.paused = bool(value.get("paused", False))
        elif key == "breakdown":
            self.last_breakdown = value
        else:
            return
        self.updated_at = time.time()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class ControlPublisher(Protocol):
    """What the routes need; tests swap in an in-memory fake."""

    conditions: Conditions

    def publish(self, key: str, value: dict[str, Any]) -> None: ...

    def kafka_ok(self) -> bool: ...

    def close(self) -> None: ...


@dataclass
class KafkaControl:
    """Produces control messages and tails the compacted topic for the current state."""

    bootstrap: str
    topic: str
    conditions: Conditions = field(default_factory=Conditions)
    _stop: threading.Event = field(default_factory=threading.Event, repr=False)
    _thread: threading.Thread | None = field(default=None, repr=False)
    _producer: Any = field(default=None, repr=False)

    def start(self) -> None:
        from confluent_kafka import Producer

        self._producer = Producer(
            {"bootstrap.servers": self.bootstrap, "acks": "all", "socket.timeout.ms": 5000}
        )
        self._thread = threading.Thread(target=self._follow, name="sim-control", daemon=True)
        self._thread.start()

    def publish(self, key: str, value: dict[str, Any]) -> None:
        if self._producer is None:
            raise RuntimeError("KafkaControl.start() was not called")
        self._producer.produce(self.topic, key=key.encode(), value=json.dumps(value).encode())
        remaining = self._producer.flush(5)
        if remaining:
            raise TimeoutError("Kafka did not acknowledge the control message within 5 s")
        # Reflect it immediately; the follower thread will see the same value shortly.
        self.conditions.apply(key, value)

    def kafka_ok(self) -> bool:
        if self._producer is None:
            return False
        try:
            md = self._producer.list_topics(timeout=2)
        except Exception:
            return False
        return self.topic in md.topics

    def _follow(self) -> None:
        """Read the topic from the beginning, then keep up (no consumer group, no commits)."""
        from confluent_kafka import OFFSET_BEGINNING, Consumer, TopicPartition

        while not self._stop.is_set():
            try:
                consumer = Consumer(
                    {
                        "bootstrap.servers": self.bootstrap,
                        "group.id": "api-sim-control-follower",
                        "enable.auto.commit": False,
                        "enable.partition.eof": False,
                    }
                )
                md = consumer.list_topics(self.topic, timeout=5)
                parts = md.topics[self.topic].partitions if self.topic in md.topics else {}
                if not parts:
                    consumer.close()
                    self._stop.wait(5)
                    continue
                consumer.assign([TopicPartition(self.topic, p, OFFSET_BEGINNING) for p in parts])
                while not self._stop.is_set():
                    msg = consumer.poll(1.0)
                    if msg is None or msg.error():
                        continue
                    key, raw = msg.key(), msg.value()
                    if key is None or raw is None:
                        continue
                    try:
                        value = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(value, dict):
                        self.conditions.apply(key.decode(), value)
                consumer.close()
            except Exception as exc:
                log.warning("sim_control follower error: %s; retrying in 5 s", exc)
                self._stop.wait(5)

    def close(self) -> None:
        self._stop.set()
        if self._producer is not None:
            self._producer.flush(2)
