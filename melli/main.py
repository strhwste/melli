import asyncio
import socket, logging, os, secrets, json, sys
import uvicorn
from . import config
from .db import DB
from .engine import Engine
from .litellm_sync import Sync
from .profiles import FULL
from .api import create_app


class JsonFmt(logging.Formatter):
    def format(self, r):
        m = r.getMessage()
        return m if m.startswith("{") else json.dumps({"level": r.levelname, "msg": m})


def build():
    cfg = config.load()
    os.makedirs(cfg["data_dir"], exist_ok=True)
    h = logging.StreamHandler(sys.stdout); h.setFormatter(JsonFmt())
    logging.basicConfig(level=logging.INFO, handlers=[h])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    db = DB(os.path.join(cfg["data_dir"], "melli.db"))
    from . import preset as _preset
    pre = None
    try:                                           # F22.1: organisation preset, before anything reads aliases or settings
        pre = _preset.load(cfg)
        _preset.apply_static(db, pre)
    except Exception:
        logging.exception("preset could not be applied")
    engine = Engine(db, cfg)
    sync = Sync(engine)
    app = create_app(engine, sync)

    @app.on_event("startup")
    async def start():
        try:
            from . import review
            review.note_version(engine)                # the weekly report sets findings against versions
        except Exception:
            logging.exception("could not note the version")
        asyncio.create_task(engine.run())
        asyncio.create_task(sync.run())
        asyncio.create_task(engine.ondemand.run())
        asyncio.create_task(ensure_client_key(db, cfg, sync))
        asyncio.create_task(_preset_keys(db, cfg, sync, pre))
        async def access_loop():                   # #5: move MCP servers into the group "melli-alle" once LiteLLM answers
            from .profiles import MIGRATED
            while not db.get(MIGRATED):
                await asyncio.sleep(20)
                try:
                    await app.state.ensure_access()
                except Exception:
                    pass
        asyncio.create_task(access_loop())
        from . import auto as _auto
        asyncio.create_task(_auto.warmup(engine))
        asyncio.create_task(tailscale_loop(engine))
        async def stinson_loop():
            while True:
                try:
                    await app.state.stinson_poll()
                except Exception:
                    logging.getLogger("melli").exception("stinson poll failed")
                await asyncio.sleep(30)
        asyncio.create_task(stinson_loop())
        from . import ha, jobs
        asyncio.create_task(jobs.run(engine))
        asyncio.create_task(ha.run(engine, engine.devices_view, sync))
        asyncio.create_task(engine.hass.run())
        asyncio.create_task(engine.power.run())
        start_watchdog(asyncio.get_running_loop())
    return app


WATCHDOG_S = 120


def start_watchdog(loop, limit_s=WATCHDOG_S, exit_fn=None):
    """If the event loop stops answering (something blocks it), Melli is stuck: the page and the pool hang.
    A thread pokes the loop every 10 s; after limit_s without an answer it ends the process and Docker starts it again."""
    import threading, time
    seen = [time.monotonic()]
    exit_fn = exit_fn or (lambda: os._exit(1))

    def poke():
        seen[0] = time.monotonic()

    def watch():
        while True:
            time.sleep(10)
            if loop.is_closed():
                return
            loop.call_soon_threadsafe(poke)
            if time.monotonic() - seen[0] > limit_s:
                print(json.dumps({"level": "ERROR", "msg": f"watchdog: no answer for {limit_s} s, restarting"}), flush=True)
                exit_fn()
                return
    t = threading.Thread(target=watch, name="melli-watchdog", daemon=True)
    t.start()
    return t


async def tailscale_loop(engine):
    from . import tailscale
    while True:
        try:
            await tailscale.tailscale_round(engine, only_tag=engine.s("tailscale_tag"))
        except Exception:
            logging.getLogger("melli").exception("tailscale round failed")
        await asyncio.sleep(60)


async def ensure_client_key(db, cfg, sync):
    """One default client key for OpenCode & co. (N5). Created via LiteLLM virtual keys."""
    if db.get("client_key"):
        return
    for _ in range(60):
        try:
            r = await sync.http.post(f"{cfg['litellm_url']}/key/generate", headers=sync.headers(),
                                     json={"key_alias": "melli-default-client", "metadata": {"created_by": "melli"}, "object_permission": dict(FULL)})
            if r.status_code < 300:
                db.put("client_key", r.json()["key"]); return
        except Exception:
            pass
        await asyncio.sleep(5)


async def _preset_keys(db, cfg, sync, pre):
    from . import preset
    try:
        await preset.ensure_keys(db, cfg, sync, pre)
    except Exception:
        logging.exception("preset keys failed")


def main():
    app = build()
    cfg = app.extra if False else config.load()
    host, port = cfg["bind"], cfg["port"]
    if host in ("0.0.0.0", "") and not _port_free(host, port):
        # Something (typically `tailscale serve` on this port) holds the port on a single address, which blocks the
        # wildcard. Bind every other local address instead, so the control plane stays reachable.
        addrs = [a for a in _local_ipv4() if a != "0.0.0.0" and not _is_tailscale(a) and _port_free(a, port)]
        if addrs:
            print(f"port {port} is taken on a wildcard bind, binding {', '.join(addrs)}", flush=True)
            socks = []
            for a in addrs:
                sk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sk.bind((a, port)); sk.listen(128); socks.append(sk)
            uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=socks)
            return
    uvicorn.run(app, host=host, port=port, log_level="warning")


def _port_free(host, port):
    sk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sk.bind((host, port)); return True
    except OSError:
        return False
    finally:
        sk.close()


def _is_tailscale(ip):
    a = [int(x) for x in ip.split(".")]
    return a[0] == 100 and 64 <= a[1] <= 127


def _local_ipv4():
    import fcntl, struct
    out = []
    for _, name in socket.if_nameindex():
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            out.append(socket.inet_ntoa(fcntl.ioctl(sk.fileno(), 0x8915, struct.pack("256s", name.encode()[:15]))[20:24]))
        except OSError:
            pass
        finally:
            sk.close()
    return out


if __name__ == "__main__":
    main()
