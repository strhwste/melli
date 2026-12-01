"""F15 busy / battery state from agent reports. Pure rules, easy to test. Agent reports state + rule only (F15.6)."""
import time

HYST = 10  # percentage points above threshold before a device returns (F15.8)


def decide(report: dict, current: str, settings: dict | None = None) -> tuple[str, str]:
    """-> (usage_state, reason). usage_state in frei | belegt | nicht stören | pool-modus | akku"""
    s = {"batt_min": 50, "batt_abort": 15, "batt_policy": "ab50_niedrig", **(settings or {})}
    if report.get("manual") == "nicht stören":
        return "nicht stören", "manuell: nicht stören"
    manual_pool = report.get("manual") == "pool-modus"
    on_ac = report.get("on_ac_power")
    pct = report.get("battery_percent")
    if on_ac is False and not manual_pool:
        if report.get("power_saver"):
            return "akku", "Energiesparmodus"
        if s["batt_policy"] == "nie":
            return "akku", "Akkubetrieb"
        if pct is not None:
            thr = s["batt_min"] + (HYST if current == "akku" else 0)
            if pct < thr:
                return "akku", f"Akku {pct:.0f} %"
    if report.get("throttled"):
        return "akku", "thermische Drosselung"
    if report.get("busy_reason") and not manual_pool:
        return "belegt", report["busy_reason"]
    return ("pool-modus" if manual_pool else "frei"), ""


def abort_running(report: dict, s: dict | None = None) -> bool:
    """F15.8: below 15 % running requests are aborted and rerouted."""
    thr = (s or {}).get("batt_abort", 15)
    return report.get("on_ac_power") is False and report.get("battery_percent") is not None and report["battery_percent"] < thr


def apply_report(engine, report: dict) -> dict | None:
    db = engine.db
    d = None
    for mac in ([report["mac"]] if report.get("mac") else []) + list(report.get("macs") or []):
        d = db.one("SELECT * FROM devices WHERE mac=? AND state!='seen'", (str(mac).lower(),)) or db.one("SELECT * FROM devices WHERE mac=?", (str(mac).lower(),))
        if d:
            break
    if not d and report.get("hostname"):
        d = db.one("SELECT * FROM devices WHERE hostname=? OR display_name=?", (report["hostname"], report["hostname"]))
    if not d:
        return None
    # F15.4: free again only 5 min after the last busy signal
    hold = float(engine.s("free_after_s", 300))
    prev = d["usage_state"]
    state, reason = decide(report, prev, engine.s("usage_settings", {}))
    now = time.time()
    last_busy = float(db.get(f"busy_at:{d['id']}", 0))
    if state in ("belegt", "akku"):
        db.put(f"busy_at:{d['id']}", now)
    elif prev in ("belegt",) and now - last_busy < hold and state == "frei":
        state, reason = "belegt", "wartet auf 5 min Ruhe"
    upd = dict(usage_state=state, usage_reason=reason, battery_percent=report.get("battery_percent"),
               on_ac_power=None if report.get("on_ac_power") is None else int(bool(report["on_ac_power"])))
    if report.get("gpu"):
        import json
        upd["gpu_stats"] = json.dumps(report["gpu"])
    db.update("devices", "id", d["id"], **upd)
    db.put(f"report_at:{d['id']}", now)          # the idle switch-off only trusts "frei" while the agent keeps reporting
    if state != prev:
        db.log(d["id"], "usage", f"{prev} -> {state} {reason}")
        engine.changed(); engine.bus.publish("devices")
    return {"device_id": d["id"], "usage_state": state, "reason": reason, "abort_running": abort_running(report)}
