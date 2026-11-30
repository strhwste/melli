"""F14.1 inventory: read-only look at a machine before anything is installed. Fixed command, no user input in it (N6)."""
TOOLS = ["ollama", "lms", "tmux", "opencode", "tailscale", "docker", "ethtool"]
COMMAND = (
    "echo OS=$(. /etc/os-release 2>/dev/null && echo \"$PRETTY_NAME\" || uname -s); echo KERNEL=$(uname -r); echo CPUS=$(nproc 2>/dev/null); "
    "echo CPU=$(grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2 | sed 's/^ //'); echo MEM=$(free -m 2>/dev/null | awk 'NR==2{print $2\" \"$7}'); "
    "echo DISK=$(df -BG / 2>/dev/null | awk 'NR==2{print $2\" \"$4}'); "
    "echo GPU=$(nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader 2>/dev/null | head -1 || true); "
    "lspci -mm 2>/dev/null | grep -iE '\"(VGA compatible controller|3D controller|Display controller)\"' | head -4 | while IFS= read -r l; do echo \"GPUN=$l\"; done; "
    "system_profiler SPDisplaysDataType 2>/dev/null | grep 'Chipset Model' | head -4 | sed 's/^ *Chipset Model: /GPUN=mac:/'; "
    + " ".join(f"command -v {t} >/dev/null 2>&1 && echo HAS={t} || echo NO={t};" for t in TOOLS)
)


# Windows: the same facts through PowerShell (sent as -EncodedCommand so no quoting can go wrong)
WIN_SCRIPT = (
    "$os=Get-CimInstance Win32_OperatingSystem; \"OS=$($os.Caption)\"; \"KERNEL=$($os.Version)\"; \"CPUS=$([Environment]::ProcessorCount)\"; "
    "\"CPU=$((Get-CimInstance Win32_Processor | Select-Object -First 1).Name)\"; \"MEM=$([int]($os.TotalVisibleMemorySize/1024)) $([int]($os.FreePhysicalMemory/1024))\"; "
    "$d=Get-PSDrive C; \"DISK=$([int](($d.Used+$d.Free)/1GB))G $([int]($d.Free/1GB))G\"; "
    "Get-CimInstance Win32_VideoController | ForEach-Object { \"GPUN=win:$($_.Name)\" }; "
    "foreach($t in 'ollama','lms','tmux','opencode','tailscale','docker'){ if(Get-Command $t -ErrorAction SilentlyContinue){\"HAS=$t\"}else{\"NO=$t\"} }"
)


def windows_command() -> str:
    import base64
    return "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(WIN_SCRIPT.encode("utf-16-le")).decode()


def gpu_name(raw: str) -> str:
    """One line of GPU info -> a readable name. Handles `lspci -mm`, macOS 'Chipset Model' and Windows video controllers."""
    import re
    raw = raw.strip()
    if raw.startswith("mac:") or raw.startswith("win:"):
        return raw.split(":", 1)[1].strip()
    q = re.findall(r'"([^"]*)"', raw)
    if len(q) < 3:
        return raw
    v = q[1].lower()
    vendor = "NVIDIA" if "nvidia" in v else "AMD" if (re.search(r"\b(amd|ati)\b", v) or "advanced micro" in v) else q[1].split()[0]   # whole words: "Corporation" must not match "ati"
    dev = q[2]
    m = re.search(r"\[([^\]]+)\]", dev)
    return f"{vendor} {m.group(1) if m else dev}".strip()


def parse(out: str) -> dict:
    d = {"tools": {}, "gpu": None, "gpus": []}
    for line in out.splitlines():
        k, _, v = line.partition("=")
        v = v.strip()
        if k == "HAS":
            d["tools"][v] = True
        elif k == "NO":
            d["tools"][v] = False
        elif k == "GPU":
            d["gpu"] = v or None
        elif k == "GPUN" and v:
            n = gpu_name(v)
            if n and n not in d["gpus"]:
                d["gpus"].append(n)
        elif k == "MEM" and v:
            t, a = (v.split() + ["0"])[:2]
            d["mem_total_mb"], d["mem_available_mb"] = int(t), int(a)
        elif k == "DISK" and v:
            t, f = (v.split() + ["0G"])[:2]
            d["disk_total_gb"], d["disk_free_gb"] = int(t.rstrip("G")), int(f.rstrip("G"))
        elif k in ("OS", "KERNEL", "CPU", "CPUS"):
            d[k.lower()] = v
    d["notes"] = []
    if d["gpu"] or d["gpus"]:
        d["notes"].append("GPU-Treiber/CUDA werden nur geprueft, nie installiert (F14.7)")
    missing = [t for t, ok in d["tools"].items() if not ok]
    if missing:
        d["notes"].append("fehlt: " + ", ".join(missing))
    return d
