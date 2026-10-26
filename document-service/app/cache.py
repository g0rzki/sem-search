import json
import logging

from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

logger = logging.getLogger(__name__)


def make_redis(url: str):
    # Short timeouts and no retries: a missing cache must not slow the API down.
    return Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=0.3,
        socket_timeout=0.3,
        retry=Retry(NoBackoff(), 0),
    )


class JsonCache:
    """Optional cache of JSON objects. A Redis failure never undoes a database commit."""

    def __init__(self, client, prefix: str, ttl: int, resource_name: str) -> None:
        if ttl <= 0:
            raise ValueError("TTL must be positive")
        self.client, self.prefix, self.ttl = client, prefix, ttl
        self.resource_name = resource_name

    def is_available(self) -> bool:
        try:
            return bool(self.client.ping())
        except RedisError:
            return False

    def key(self, resource_id) -> str:
        return f"{self.prefix}:{self.resource_name}:{resource_id}"

    def get(self, resource_id):
        """Return (value, source), where source is HIT, MISS or BYPASS."""
        try:
            raw = self.client.get(self.key(resource_id))
            if raw is None:
                return None, "MISS"
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError("Expected a JSON object")
            return value, "HIT"
        except RedisError:
            logger.warning("Cache unavailable; reading the database")
            return None, "BYPASS"
        except (ValueError, TypeError):
            logger.warning("Invalid cached JSON; reading the database")
            self.delete(resource_id)
            return None, "MISS"

    def put(self, resource_id, value: dict) -> bool:
        try:
            self.client.set(self.key(resource_id), json.dumps(value), ex=self.ttl)
            return True
        except RedisError:
            logger.warning("Cannot store the value in cache")
            return False

    def delete(self, resource_id) -> bool:
        try:
            self.client.delete(self.key(resource_id))
            return True
        except RedisError:
            logger.warning("Invalidation failed; the old value may stay until TTL")
            return False
