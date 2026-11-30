"""T9 helper: opens /ws/terminal/<id> like the browser does and runs a command. Run inside the control container."""
import asyncio, json, os, sys, urllib.request
import websockets

did = sys.argv[1]; cmd = sys.argv[2]
req = urllib.request.Request("http://127.0.0.1:8770/api/login", json.dumps({"password": os.environ["MELLI_ADMIN_PASSWORD"]}).encode(), {"content-type": "application/json"})
cookie = urllib.request.urlopen(req).headers["set-cookie"].split(";")[0]

async def main():
    async with websockets.connect(f"ws://127.0.0.1:8770/ws/terminal/{did}", additional_headers={"Cookie": cookie}) as ws:
        await ws.send(json.dumps({"type": "resize", "cols": 100, "rows": 30}))
        await asyncio.sleep(1.5)
        await ws.send((cmd + "\n").encode())
        out = b""
        try:
            while True:
                out += await asyncio.wait_for(ws.recv(), 3)
        except Exception:
            pass
        print(out.decode(errors="replace")[-600:])
asyncio.run(main())
