import os

from py_eureka_client.eureka_client import EurekaClient


def make_eureka_client(default_name: str, default_port: int) -> EurekaClient:
    """Client that registers this instance in Eureka and reads the registry."""
    return EurekaClient(
        eureka_server=os.getenv("EUREKA_SERVER_URL", "http://127.0.0.1:8761"),
        eureka_context="/eureka",
        app_name=os.getenv("SERVICE_NAME", default_name),
        instance_ip=os.getenv("INSTANCE_IP", "127.0.0.1"),
        instance_host=os.getenv("INSTANCE_HOST", "localhost"),
        instance_port=int(os.getenv("SERVICE_PORT", str(default_port))),
        # Pass HTTP errors of a called service to the endpoint, so 404 stays 404.
        strict_service_error_policy=False,
    )
