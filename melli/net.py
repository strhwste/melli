"""Network helpers: ARP/neighbor table, light ARP sweep, Wake-on-LAN, subnet detection."""
import asyncio, ipaddress, socket


def arp_table(path="/proc/net/arp") -> dict[str, str]:
    """ip -> mac (complete entries only). Passive: generates no traffic."""
    out = {}
    try:
        with open(path) as f:
            next(f, None)
            for line in f:
                p = line.split()
                if len(p) >= 4 and p[2] != "0x0" and p[3] != "00:00:00:00:00:00":
                    out[p[0]] = p[3].lower()
    except OSError:
        pass
    return out


async def arp_poke(cidr: str):
    """Slim ARP resolution: a 1-byte UDP datagram per address to the discard port. No port scan."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setblocking(False)
    try:
        for h in ipaddress.ip_network(cidr, strict=False).hosts():
            try:
                s.sendto(b"\0", (str(h), 9))
            except (BlockingIOError, OSError):
                await asyncio.sleep(0.01)
            await asyncio.sleep(0)
    finally:
        s.close()
    await asyncio.sleep(1.0)


def wake_on_lan(mac: str, broadcast: str = "255.255.255.255", port: int = 9):
    raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    if len(raw) != 6:
        raise ValueError("bad MAC")
    pkt = b"\xff" * 6 + raw * 16
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        s.sendto(pkt, (broadcast, port))
        s.sendto(pkt, (broadcast, 7))
    finally:
        s.close()
    return len(pkt)


def local_subnet() -> str | None:
    """Best-effort /24 of the primary interface."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))
        ip = s.getsockname()[0]
        s.close()
        return str(ipaddress.ip_network(f"{ip}/24", strict=False))
    except Exception:
        return None


def reverse_dns(ip: str) -> str:
    try:
        return socket.gethostbyaddr(ip)[0].split(".")[0]
    except Exception:
        return ""
