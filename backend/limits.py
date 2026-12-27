"""What the owner of a hosted Index allows its user. A local Index, and the owner's own, have no limits.

Set once at the start, from the environment. Nothing in the database or the API changes it.
"""

import ipaddress
import socket
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import httpx
import httpx2

if TYPE_CHECKING:
    from .providers.shared import SharedProvider

NOT_HERE = "isn't available in this Index."
NOT_FOR_GUESTS = "aren't available for guests. Ask the owner of this Index for an invitation."


@dataclass(frozen=True)
class Limits:
    limited: bool = False  # no commands, only https to public addresses, and of Google's apps only `google_apps`
    google_apps: tuple[str, ...] = ()
    google_client: dict | None = field(default=None, repr=False)  # the owner's, used instead of one of the user's own
    provider: "SharedProvider | None" = None  # a model provider that the owner pays for
    user_name: str = ""  # shown until the user chooses another
    guest: bool = False  # someone from an open link, who can only chat: no apps, no routines, no agents that start others

    def __post_init__(self) -> None:
        if self.guest and not self.limited:
            raise ValueError("a guest has limits")


current = Limits()


def start(limits: Limits) -> None:
    global current, _watching
    current = limits
    if limits.limited and not _watching:
        sys.addaudithook(_on_event)  # it can't be removed again, so it looks at `current` each time
        _watching = True


# Where Index may connect to

_watching = False
NAT64 = ipaddress.ip_network("64:ff9b::/96")


def is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6:
        inner = ip.ipv4_mapped or ip.sixtofour or (ipaddress.ip_address(int(ip) & 0xFFFFFFFF) if ip in NAT64 else None)
        if inner:
            return is_public(str(inner))
        if int(ip) < 1 << 32:  # an old way to write an IPv4 address
            return False
    return ip.is_global and not ip.is_multicast


def _on_event(event: str, args: tuple) -> None:
    """Python calls this for every connection of this process, after the name was looked up. So it doesn't matter which
    library connects, or whether a redirect or a name that changed its address led there."""
    if event != "socket.connect" or not current.limited:
        return
    connecting, address = args
    if connecting.family in (socket.AF_INET, socket.AF_INET6) and not is_public(str(address[0])):
        raise ConnectionRefusedError("Only public addresses are allowed")


def host_of(url: str) -> str:
    """The host as it goes on the wire, so that another way to write it is still the same one."""
    try:
        return httpx.URL(url).raw_host.decode("ascii").lower().rstrip(".")
    except (httpx.InvalidURL, UnicodeError):
        return ""


def refused(url: str) -> str | None:
    """Why the user may not have Index connect to this address, or None. Its IP address is checked when connecting."""
    if not current.limited:
        return None
    if not url.lower().startswith("https://"):
        return "Use an address that starts with https://"
    host = host_of(url)
    if current.provider and host == host_of(current.provider.base_url):  # it could get the owner's key there
        return f"{current.provider.name} is already set up in this Index, so its address can't be used for anything else."
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None
    return None if is_public(host.strip("[]")) else "Only addresses on the internet can be used here."


def _guard(library):
    async def check(request) -> None:
        if reason := refused(str(request.url)):
            raise library.UnsupportedProtocol(reason, request=request)

    return {"request": [check]}  # called for each request, those of redirects too


def http_client(**options) -> httpx.AsyncClient:
    return httpx.AsyncClient(**options, event_hooks=_guard(httpx)) if current.limited else httpx.AsyncClient(**options)


def http2_client(**options) -> httpx2.AsyncClient:
    """For the MCP and Anthropic libraries, which use httpx2."""
    return httpx2.AsyncClient(**options, event_hooks=_guard(httpx2)) if current.limited else httpx2.AsyncClient(**options)
