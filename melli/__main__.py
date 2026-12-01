"""Command line: `python -m melli scan <cidr|host> [--json]`. Uses the same server recognition as the app (plugins.py)."""
import asyncio, ipaddress, json, sys
import httpx
from . import plugins


async def scan(hosts, ports=None, parallel=64, connect_timeout=0.3):
    """Open ports first (cheap), then ask each open port what server it is. Returns [{host, port, type, models}]."""
    ports = ports or plugins.DEFAULT_PORTS
    sem = asyncio.Semaphore(parallel)
    found = []
    async with httpx.AsyncClient(timeout=3) as c:
        async def one(h, p):
            async with sem:
                try:
                    _, w = await asyncio.wait_for(asyncio.open_connection(h, p), connect_timeout)
                    w.close()
                except Exception:
                    return
                fp = await plugins.fingerprint(c, h, p)
                if fp:
                    found.append({"host": h, "port": p, "type": fp.server_type, "models": [m.id for m in fp.models]})

        await asyncio.gather(*(one(h, p) for h in hosts for p in ports))
    return sorted(found, key=lambda r: (ipaddress.ip_address(r["host"]), r["port"]))


def subnet_hosts(cidr):
    return [str(i) for i in ipaddress.ip_network(cidr, strict=False).hosts()]


def main(argv=None):
    a = sys.argv[1:] if argv is None else argv
    if not a or a[0] != "scan" or len(a) < 2:
        print("usage: melli scan <cidr|host> [--json]")
        return 2
    target = a[1]
    hosts = subnet_hosts(target) if "/" in target else [target]
    res = asyncio.run(scan(hosts))
    if "--json" in a:
        print(json.dumps(res, indent=2))
    else:
        for r in res:
            print(f"{r['host']}:{r['port']}  {r['type']:<10} {len(r['models'])} models: {', '.join(r['models'][:5])}")
        if not res:
            print("no inference servers found")
    return 0


if __name__ == "__main__":
    sys.exit(main())
