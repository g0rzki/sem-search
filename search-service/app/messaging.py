import json
import os
from collections import deque
from typing import Any, Callable

EXCHANGE_NAME = "semsearch.events"


class BrokerUnavailableError(RuntimeError):
    """The message broker cannot be reached or rejected the operation."""


class InvalidEventError(ValueError):
    """The handler could not process an event; the message went back to the queue."""


class InMemoryEventBroker:
    """Broker test double: keeps queues in memory, no network."""

    def __init__(self, down: bool = False) -> None:
        self.down = down
        self.published: list[tuple[str, dict[str, Any]]] = []
        self._queues: dict[str, deque[dict[str, Any]]] = {}
        self._bindings: dict[str, list[str]] = {}
        self.closed = False

    def bind_queue(self, queue_name: str, routing_key: str) -> None:
        if self.down:
            raise BrokerUnavailableError("RabbitMQ is unavailable")
        self._queues.setdefault(queue_name, deque())
        queues = self._bindings.setdefault(routing_key, [])
        if queue_name not in queues:
            queues.append(queue_name)

    def publish(self, routing_key: str, event: dict[str, Any]) -> None:
        self.publish_many(routing_key, [event])

    def publish_many(self, routing_key: str, events: list[dict[str, Any]]) -> None:
        if self.down:
            raise BrokerUnavailableError("RabbitMQ is unavailable")
        for event in events:
            payload = json.loads(json.dumps(event))
            self.published.append((routing_key, payload))
            for queue_name in self._bindings.get(routing_key, []):
                self._queues.setdefault(queue_name, deque()).append(payload)

    def consume_available(
        self, queue_name: str, handler: Callable[[dict[str, Any]], None], limit: int = 50
    ) -> int:
        if self.down:
            raise BrokerUnavailableError("RabbitMQ is unavailable")
        queue = self._queues.setdefault(queue_name, deque())
        processed = 0
        while queue and processed < limit:
            try:
                handler(queue[0])
            except Exception as exc:
                # The message stays in the queue, like basic_nack with requeue.
                raise InvalidEventError(str(exc)) from exc
            # Removed only after the handler succeeded, like basic_ack.
            queue.popleft()
            processed += 1
        return processed

    def close(self) -> None:
        self.closed = True


class RabbitEventBroker:
    """Publishes and reads JSON events through RabbitMQ (AMQP 0-9-1, pika)."""

    def __init__(self, amqp_url: str | None = None, exchange_name: str = EXCHANGE_NAME) -> None:
        self.amqp_url = amqp_url or os.getenv(
            "RABBITMQ_URL", "amqp://guest:guest@127.0.0.1:5672/%2F"
        )
        self.exchange_name = exchange_name

    def _open_connection(self):
        import pika

        params = pika.URLParameters(self.amqp_url)
        params.socket_timeout = 2.0
        params.blocked_connection_timeout = 2.0
        try:
            return pika.BlockingConnection(params)
        except Exception as exc:
            raise BrokerUnavailableError("RabbitMQ is unavailable") from exc

    def _declare_exchange(self, channel) -> None:
        channel.exchange_declare(
            exchange=self.exchange_name, exchange_type="topic", durable=True
        )

    def bind_queue(self, queue_name: str, routing_key: str) -> None:
        connection = self._open_connection()
        try:
            channel = connection.channel()
            self._declare_exchange(channel)
            channel.queue_declare(queue=queue_name, durable=True)
            channel.queue_bind(
                exchange=self.exchange_name, queue=queue_name, routing_key=routing_key
            )
        except Exception as exc:
            raise BrokerUnavailableError("Failed to declare queue or binding") from exc
        finally:
            if connection.is_open:
                connection.close()

    def publish(self, routing_key: str, event: dict[str, Any]) -> None:
        self.publish_many(routing_key, [event])

    def publish_many(self, routing_key: str, events: list[dict[str, Any]]) -> None:
        """Publishes the events in order over one connection."""
        import pika

        connection = self._open_connection()
        try:
            channel = connection.channel()
            self._declare_exchange(channel)
            for event in events:
                channel.basic_publish(
                    exchange=self.exchange_name,
                    routing_key=routing_key,
                    body=json.dumps(event).encode("utf-8"),
                    properties=pika.BasicProperties(
                        content_type="application/json",
                        delivery_mode=pika.DeliveryMode.Persistent,
                        message_id=str(event.get("event_id", "")),
                    ),
                )
        except Exception as exc:
            raise BrokerUnavailableError("Failed to publish event to RabbitMQ") from exc
        finally:
            if connection.is_open:
                connection.close()

    def consume_available(
        self, queue_name: str, handler: Callable[[dict[str, Any]], None], limit: int = 50
    ) -> int:
        connection = self._open_connection()
        processed = 0
        try:
            channel = connection.channel()
            self._declare_exchange(channel)
            channel.queue_declare(queue=queue_name, durable=True)
            while processed < limit:
                method, _properties, body = channel.basic_get(queue=queue_name, auto_ack=False)
                if method is None:
                    break
                try:
                    handler(json.loads(body.decode("utf-8")))
                except Exception as exc:
                    # Back to the queue; ack only after the change is saved.
                    channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
                    raise InvalidEventError(str(exc)) from exc
                channel.basic_ack(delivery_tag=method.delivery_tag)
                processed += 1
            return processed
        except InvalidEventError:
            raise
        except Exception as exc:
            raise BrokerUnavailableError("Failed to consume from RabbitMQ") from exc
        finally:
            if connection.is_open:
                connection.close()

    def close(self) -> None:
        pass
