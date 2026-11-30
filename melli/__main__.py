import asyncio, sys, json
from .discovery import scan, subnet_hosts


def main(argv=None):
    a = argv or sys.argv[1:]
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
