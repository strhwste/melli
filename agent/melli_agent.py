#!/usr/bin/env python3
"""Melli agent (Linux reference implementation of F11/F15). Reports state and rule only: no window titles, no process lists.
Spec asks for a single binary (Go/Rust) with tray icon for Windows/macOS/Linux; this script defines the protocol and runs on Linux.
Usage: MELLI_URL=http://pool:8770 MELLI_AGENT_TOKEN=... python3 melli_agent.py"""
import json, os, socket, subprocess, time, urllib.request

URL = os.environ.get("MELLI_URL", "http://127.0.0.1:8770")
TOKEN = os.environ.get("MELLI_AGENT_TOKEN", "")
BUSY_PROCS = [p.strip().lower() for p in os.environ.get("MELLI_BUSY", "steam,epicgameslauncher,ableton,blender,cinema4d,resolve,vlc,spotify").split(",")]
IDLE_MIN = float(os.environ.get("MELLI_IDLE_MIN", "10"))


def procs():
    out = set()
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            out.add(open(f"/proc/{pid}/comm").read().strip().lower())
        except OSError:
            pass
    return out


def battery():
    base = "/sys/class/power_supply"
    pct, ac = None, None
    try:
        for n in os.listdir(base):
            t = open(f"{base}/{n}/type").read().strip()
            if t == "Battery":
                pct = float(open(f"{base}/{n}/capacity").read())
            elif t == "Mains":
                ac = open(f"{base}/{n}/online").read().strip() == "1"
    except OSError:
        pass
    return pct, (ac if pct is not None else None)


def gpu():
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total,utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=5).stdout.strip().splitlines()[0].split(",")
        u, t, util, temp = [float(x) for x in r]
        return {"mem_used": u, "mem_total": t, "util": util, "temp": temp}
    except Exception:
        return None


def report():
    pct, ac = battery()
    names = procs()
    hit = next((b for b in BUSY_PROCS if b and any(b in n for n in names)), None)
    rep = {"hostname": socket.gethostname(), "battery_percent": pct, "on_ac_power": ac, "gpu": gpu()}
    if hit:
        rep["busy_reason"] = "belegt: Programm"   # F15.6: rule only, never the process name
    return rep


def post(rep):
    req = urllib.request.Request(URL + "/api/agent/report", json.dumps(rep).encode(), {"content-type": "application/json", "x-melli-agent": TOKEN})
    return urllib.request.urlopen(req, timeout=5).read()


if __name__ == "__main__":
    while True:
        try:
            post(report())
        except Exception as ex:
            print("report failed:", ex)
        time.sleep(5)
