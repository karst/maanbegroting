"""Announces the app on the home network, so that Home Assistant finds it by itself.

Runs as its own small container on the network of the machine, because announcements do not
leave a normal Docker network. It only tells the address of the app: it has no data, and
listens to nothing but questions for that address.
"""

import logging
import signal
import socket
import threading
from urllib.parse import urlsplit

from zeroconf import InterfaceChoice, IPVersion, ServiceInfo, Zeroconf

from backend.config import Settings

log = logging.getLogger("backend.announce")

SERVICE_TYPE = "_maanbegroting._tcp.local."


def service_info(public_url: str, address: str) -> ServiceInfo | None:
    """None when there is nothing useful to announce: the panel needs https."""
    parts = urlsplit(public_url)
    if parts.scheme != "https" or not parts.hostname:
        return None
    return ServiceInfo(
        SERVICE_TYPE,
        f"Maanbegroting.{SERVICE_TYPE}",
        addresses=[socket.inet_aton(address)],
        port=parts.port or 443,
        properties={"url": f"https://{parts.netloc}"},
        server="maanbegroting.local.",
    )


def own_address() -> str:
    """The address of this machine in the home network. Sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    url = Settings().public_base_url
    info = service_info(url, own_address())
    if info is None:
        log.info("Not announced: PUBLIC_BASE_URL has no https address")
        stop.wait()
        return
    network = Zeroconf(interfaces=InterfaceChoice.Default, ip_version=IPVersion.V4Only)
    try:
        network.register_service(info, allow_name_change=True)
        log.info("Home Assistant can now find %s", url)
        stop.wait()
    finally:
        network.close()  # also takes the announcement back


if __name__ == "__main__":
    main()
