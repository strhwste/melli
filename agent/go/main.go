// Melli agent (F11/F15): reports state and rule only - never window titles or process lists (F15.6).
// Single static binary for Linux, macOS and Windows. No tray icon yet (needs a GUI library).
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"strconv"
	"strings"
	"time"
)

type GPU struct {
	MemUsed  float64 `json:"mem_used"`
	MemTotal float64 `json:"mem_total"`
	Util     float64 `json:"util"`
	Temp     float64 `json:"temp"`
}

type Report struct {
	Hostname string   `json:"hostname"`
	Macs     []string `json:"macs,omitempty"` // to find the machine in Melli even if its name differs there
	Battery  *float64 `json:"battery_percent"`
	OnAC     *bool    `json:"on_ac_power"`
	GPU      *GPU     `json:"gpu"`
	Busy     string   `json:"busy_reason,omitempty"`
	Manual   string   `json:"manual,omitempty"`
}

func run(name string, args ...string) string {
	out, err := exec.Command(name, args...).Output()
	if err != nil {
		return ""
	}
	return string(out)
}

func processNames() []string {
	var raw string
	switch runtime.GOOS {
	case "windows":
		raw = run("tasklist", "/fo", "csv", "/nh")
	case "darwin":
		raw = run("ps", "-A", "-o", "comm=")
	default:
		raw = run("ps", "-A", "-o", "comm=")
	}
	return strings.Split(strings.ToLower(raw), "\n")
}

// F15.1 "Programme": match against a configurable list; only the rule leaves the machine.
func busyProgram(list []string) bool {
	names := processNames()
	for _, p := range list {
		if p == "" {
			continue
		}
		for _, n := range names {
			if strings.Contains(n, p) {
				return true
			}
		}
	}
	return false
}

// F15.1 "Medienwiedergabe": programs that keep the machine awake because video/audio plays.
func mediaPlaying() bool {
	switch runtime.GOOS {
	case "darwin":
		return strings.Contains(run("pmset", "-g", "assertions"), "PreventUserIdleDisplaySleep    1")
	case "windows":
		sec := ""
		for _, l := range strings.Split(run("powercfg", "/requests"), "\n") {
			l = strings.TrimSpace(l)
			if strings.HasSuffix(l, ":") {
				sec = l
				continue
			}
			if (sec == "DISPLAY:" || sec == "AWAYMODE:") && l != "" && !strings.EqualFold(l, "None.") {
				return true
			}
		}
	}
	return false
}

func battery() (*float64, *bool) {
	switch runtime.GOOS {
	case "linux":
		var pct *float64
		var ac *bool
		ents, _ := os.ReadDir("/sys/class/power_supply")
		for _, e := range ents {
			t, _ := os.ReadFile("/sys/class/power_supply/" + e.Name() + "/type")
			switch strings.TrimSpace(string(t)) {
			case "Battery":
				c, _ := os.ReadFile("/sys/class/power_supply/" + e.Name() + "/capacity")
				if v, err := strconv.ParseFloat(strings.TrimSpace(string(c)), 64); err == nil {
					pct = &v
				}
			case "Mains":
				o, _ := os.ReadFile("/sys/class/power_supply/" + e.Name() + "/online")
				v := strings.TrimSpace(string(o)) == "1"
				ac = &v
			}
		}
		if pct == nil {
			ac = nil
		}
		return pct, ac
	case "darwin":
		o := run("pmset", "-g", "batt")
		m := regexp.MustCompile(`(\d+)%`).FindStringSubmatch(o)
		if m == nil {
			return nil, nil
		}
		v, _ := strconv.ParseFloat(m[1], 64)
		ac := !strings.Contains(o, "Battery Power")
		return &v, &ac
	case "windows":
		o := run("powershell", "-NoProfile", "-Command", "$b=Get-CimInstance Win32_Battery; if($b){\"$($b.EstimatedChargeRemaining) $($b.BatteryStatus)\"}")
		f := strings.Fields(o)
		if len(f) < 2 {
			return nil, nil
		}
		v, _ := strconv.ParseFloat(f[0], 64)
		ac := f[1] != "1" // 1 = discharging
		return &v, &ac
	}
	return nil, nil
}

func gpu() *GPU {
	o := strings.TrimSpace(run("nvidia-smi", "--query-gpu=memory.used,memory.total,utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"))
	if o == "" {
		return nil
	}
	p := strings.Split(strings.Split(o, "\n")[0], ",")
	if len(p) < 4 {
		return nil
	}
	f := func(s string) float64 { v, _ := strconv.ParseFloat(strings.TrimSpace(s), 64); return v }
	g := &GPU{f(p[0]), f(p[1]), f(p[2]), f(p[3])}
	if runtime.GOOS == "windows" {
		// On laptops with two graphics chips (Intel + NVIDIA, e.g. Surface Book) nvidia-smi showed 114 MiB while the Task Manager
		// showed 2.1 GB. Windows' own counters are what the Task Manager shows; the biggest dedicated use of any adapter is the NVIDIA one.
		if v, ok := winDedicatedMiB(); ok && v > g.MemUsed {
			g.MemUsed = v
		}
	}
	return g
}

// winDedicatedMiB: dedicated graphics memory in use, from Windows' performance counters (WMI class names are the same in every
// Windows language, unlike the counter paths of Get-Counter). Largest adapter, in MiB.
func winDedicatedMiB() (float64, bool) {
	o := run("powershell", "-NoProfile", "-Command",
		"Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory | ForEach-Object { $_.DedicatedUsage }")
	best, ok := 0.0, false
	for _, l := range strings.Split(o, "\n") {
		v, err := strconv.ParseFloat(strings.TrimSpace(l), 64)
		if err == nil {
			ok = true
			if v > best {
				best = v
			}
		}
	}
	return best / 1048576, ok
}

func macs() []string {
	var out []string
	ifs, _ := net.Interfaces()
	for _, i := range ifs {
		if i.Flags&net.FlagLoopback != 0 || len(i.HardwareAddr) != 6 {
			continue
		}
		out = append(out, strings.ToLower(i.HardwareAddr.String()))
	}
	return out
}

// loadConfig reads KEY=VALUE lines from melli-agent.conf next to the program (written by Melli's installer),
// so the token never has to sit on a command line, in a plist or in a registry value. Environment variables win.
func loadConfig() {
	exe, err := os.Executable()
	if err != nil {
		return
	}
	b, err := os.ReadFile(filepath.Join(filepath.Dir(exe), "melli-agent.conf"))
	if err != nil {
		return
	}
	for _, l := range strings.Split(string(b), "\n") {
		k, v, ok := strings.Cut(strings.TrimSpace(l), "=")
		if ok && !strings.HasPrefix(k, "#") && os.Getenv(k) == "" {
			os.Setenv(strings.TrimSpace(k), strings.TrimSpace(v))
		}
	}
}

func build(list []string) Report {
	h, _ := os.Hostname()
	r := Report{Hostname: h, GPU: gpu(), Macs: macs()}
	r.Battery, r.OnAC = battery()
	if busyProgram(list) {
		r.Busy = "belegt: Programm" // rule only, never the program name
	} else if mediaPlaying() {
		r.Busy = "belegt: Medienwiedergabe"
	}
	if v := os.Getenv("MELLI_MANUAL"); v == "nicht stören" || v == "pool-modus" { // F15.5 without tray: via environment
		r.Manual = v
	}
	return r
}

func main() {
	loadConfig()
	url := os.Getenv("MELLI_URL")
	token := os.Getenv("MELLI_AGENT_TOKEN")
	if url == "" || token == "" {
		fmt.Fprintln(os.Stderr, "set MELLI_URL (e.g. http://pool:8770) and MELLI_AGENT_TOKEN")
		os.Exit(2)
	}
	list := strings.Split(strings.ToLower(envOr("MELLI_BUSY", "steam,epicgameslauncher,ableton,blender,cinema4d,resolve,vlc,spotify")), ",")
	once := len(os.Args) > 1 && os.Args[1] == "--once"
	for {
		body, _ := json.Marshal(build(list))
		req, _ := http.NewRequest("POST", strings.TrimRight(url, "/")+"/api/agent/report", bytes.NewReader(body))
		req.Header.Set("content-type", "application/json")
		req.Header.Set("x-melli-agent", token)
		resp, err := (&http.Client{Timeout: 5 * time.Second}).Do(req)
		if err != nil {
			fmt.Fprintln(os.Stderr, "report failed:", err)
		} else {
			b := new(bytes.Buffer)
			b.ReadFrom(resp.Body)
			resp.Body.Close()
			if once {
				fmt.Printf("%d %s\n", resp.StatusCode, strings.TrimSpace(b.String()))
				if resp.StatusCode >= 300 {
					os.Exit(3) // the Windows build has no console: the exit code is what the installer reads
				}
				return
			}
		}
		if once {
			os.Exit(1)
		}
		time.Sleep(5 * time.Second)
	}
}

func envOr(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}
