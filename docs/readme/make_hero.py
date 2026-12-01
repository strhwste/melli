"""Builds docs/readme/hero.svg: the animated README banner (clients -> Melli -> machines, requests fly as light dots).
Pure SVG + SMIL/CSS so it animates inside GitHub's <img>; no web fonts, no scripts.  Run: python3 docs/readme/make_hero.py"""
import os, re

W, H, CYC = 1600, 600, 8.0
HUB = (800, 340)
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Inter,Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"

clients = [("OpenCode", 200), ("Claude Code", 290), ("Hermes", 380), ("Python script", 470)]
machines = [("Gaming-PC", "RTX 4090 · qwen3 32b", 180, "ok"), ("Mac Studio", "M2 Ultra · gemma 3", 280, "ok"),
            ("Mini-PC", "Whisper · speech", 380, "ok"), ("Laptop", "asleep · wake-on-LAN", 480, "off")]
CX1, CX2 = 110, 330          # client chip left / right edge
MX1, MX2 = 1250, 1500        # machine card left / right edge

# (client index, machine index, start second, accent colour of the dot)
reqs = [(0, 0, 0.0), (1, 1, 1.1), (2, 0, 2.2), (3, 2, 3.0), (0, 1, 3.9)]


def curve(x1, y1, x2, y2):
    mx = (x1 + x2) / 2
    return f"M{x1} {y1} C{mx} {y1} {mx} {y2} {x2} {y2}"


def cpath(i):
    return curve(CX2, clients[i][1], HUB[0], HUB[1])


def mpath(j):
    return curve(HUB[0], HUB[1], MX1, machines[j][2])


def kt(*ts):
    return ";".join(f"{max(0, min(1, t / CYC)):.4f}" for t in ts)


out = []
a = out.append
a(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="Melli: requests from your tools fly through Melli to the machine that is awake">')
a("""<defs>
  <radialGradient id="bg" cx="50%" cy="40%" r="80%"><stop offset="0" stop-color="#191B33"/><stop offset=".55" stop-color="#0F1019"/><stop offset="1" stop-color="#0B0B0C"/></radialGradient>
  <radialGradient id="hubglow" cx="50%" cy="50%" r="50%"><stop offset="0" stop-color="#8B9DFF" stop-opacity=".55"/><stop offset="1" stop-color="#8B9DFF" stop-opacity="0"/></radialGradient>
  <radialGradient id="dot" cx="50%" cy="50%" r="50%"><stop offset="0" stop-color="#fff"/><stop offset=".35" stop-color="#B9C4FF"/><stop offset="1" stop-color="#8B9DFF" stop-opacity="0"/></radialGradient>
  <radialGradient id="dotok" cx="50%" cy="50%" r="50%"><stop offset="0" stop-color="#fff"/><stop offset=".35" stop-color="#8FF0C4"/><stop offset="1" stop-color="#3DDC97" stop-opacity="0"/></radialGradient>
  <linearGradient id="wing" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#C3CCFF"/><stop offset="1" stop-color="#7E8FFB"/></linearGradient>
  <linearGradient id="body" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#E4E8FF"/><stop offset="1" stop-color="#8B9DFF"/></linearGradient>
  <pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse"><path d="M40 0H0V40" fill="none" stroke="#fff" stroke-opacity=".035"/></pattern>
  <linearGradient id="fade" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0B0B0C" stop-opacity="0"/><stop offset="1" stop-color="#0B0B0C"/></linearGradient>
</defs>
<style>
  .t{font-family:""" + SANS + """}.m{font-family:""" + MONO + """}
  .ring{transform-origin:800px 340px;animation:ring 2.8s ease-out infinite}
  .ring2{animation-delay:1.4s}
  @keyframes ring{from{transform:scale(.9);opacity:.6}to{transform:scale(1.9);opacity:0}}
  .spin{transform-origin:800px 340px;animation:spin 24s linear infinite}
  @keyframes spin{to{transform:rotate(360deg)}}
  .blink{animation:blink 2s ease-in-out infinite}
  @keyframes blink{50%{opacity:.35}}
  .zz{animation:zz 3s ease-in-out infinite}
  @keyframes zz{0%{opacity:0;transform:translate(0,4px)}40%{opacity:.9}100%{opacity:0;transform:translate(6px,-10px)}}
  @media (prefers-reduced-motion:reduce){.ring,.spin,.blink,.zz{animation:none}}
</style>""")
a(f'<rect width="{W}" height="{H}" fill="url(#bg)"/><rect width="{W}" height="{H}" fill="url(#grid)"/>')
a(f'<rect y="{H-140}" width="{W}" height="140" fill="url(#fade)"/>')

# title
a(f'<text class="t" x="800" y="84" text-anchor="middle" font-size="64" font-weight="700" fill="#EDEDEF" letter-spacing="-1.5">Melli</text>')
a(f'<text class="t" x="800" y="122" text-anchor="middle" font-size="22" fill="#8B8B93">Every machine in your home network. One URL. Melli routes to whoever is awake.</text>')

# column labels
a(f'<text class="m" x="{CX1}" y="160" font-size="13" letter-spacing="2.5" fill="#6E6E78">WHO ASKS</text>')
a(f'<text class="m" x="{MX1}" y="140" font-size="13" letter-spacing="2.5" fill="#6E6E78">WHO ANSWERS</text>')

# base lines
for i in range(len(clients)):
    a(f'<path d="{cpath(i)}" fill="none" stroke="#2e2e34" stroke-width="1.5"/>')
for j, (_, _, _, st) in enumerate(machines):
    dash = ' stroke-dasharray="5 7" opacity=".55"' if st == "off" else ""
    col = "#F2555A" if st == "off" else "#2e2e34"
    a(f'<path d="{mpath(j)}" fill="none" stroke="{col}" stroke-width="1.5"{dash}/>')

# lines that light up while a request is on them
for (ci, mi, t0) in reqs:
    for d, (s, e) in ((cpath(ci), (t0, t0 + 4.2)), (mpath(mi), (t0 + 0.8, t0 + 3.4))):
        a(f'<path d="{d}" fill="none" stroke="#8B9DFF" stroke-width="2.2" opacity="0">'
          f'<animate attributeName="opacity" dur="{CYC}s" repeatCount="indefinite" values="0;0;.85;.85;0;0" keyTimes="{kt(0, s, s + .25, e - .3, e, CYC)}"/></path>')

# client chips
for i, (name, y) in enumerate(clients):
    a(f'<g><rect x="{CX1}" y="{y-26}" width="{CX2-CX1}" height="52" rx="10" fill="#121214" stroke="#26262c"/>'
      f'<text class="m" x="{CX1+20}" y="{y+6}" font-size="17" fill="#8B9DFF">&gt;_</text>'
      f'<text class="t" x="{CX1+56}" y="{y+6}" font-size="18" font-weight="600" fill="#EDEDEF">{name}</text></g>')
    busy = [(t0, t0 + 4.2) for (ci, _, t0) in reqs if ci == i]
    for s, e in busy:
        a(f'<rect x="{CX1}" y="{y-26}" width="{CX2-CX1}" height="52" rx="10" fill="none" stroke="#8B9DFF" stroke-width="1.5" opacity="0">'
          f'<animate attributeName="opacity" dur="{CYC}s" repeatCount="indefinite" values="0;0;1;1;0;0" keyTimes="{kt(0, s, s+.2, e-.3, e, CYC)}"/></rect>')

# machine cards
for j, (name, sub, y, st) in enumerate(machines):
    off = st == "off"
    a(f'<g opacity="{.6 if off else 1}"><rect x="{MX1}" y="{y-36}" width="{MX2-MX1}" height="72" rx="10" fill="#121214" stroke="{"#3a2226" if off else "#1f3b31"}"/>'
      f'<text class="t" x="{MX1+20}" y="{y-5}" font-size="18" font-weight="600" fill="#EDEDEF">{name}</text>'
      f'<text class="m" x="{MX1+20}" y="{y+20}" font-size="13" fill="#8B8B93">{sub}</text>'
      f'<circle cx="{MX2-22}" cy="{y-11}" r="5" fill="{"#5b5b63" if off else "#3DDC97"}"{"" if off else " class=\"blink\""}/></g>')
    if off:
        a(f'<text class="t zz" x="{MX2-48}" y="{y-14}" font-size="13" font-weight="700" fill="#8B8B93">z</text>')
    busy = [(t0 + 1.4, t0 + 2.7) for (_, mi, t0) in reqs if mi == j]
    for s, e in busy:
        a(f'<rect x="{MX1}" y="{y-36}" width="{MX2-MX1}" height="72" rx="10" fill="#8B9DFF" fill-opacity=".06" stroke="#8B9DFF" stroke-width="1.5" opacity="0">'
          f'<animate attributeName="opacity" dur="{CYC}s" repeatCount="indefinite" values="0;0;1;1;0;0" keyTimes="{kt(0, s, s+.15, e-.2, e, CYC)}"/></rect>'
          f'<rect x="{MX1+20}" y="{y+28}" width="0" height="3" rx="1.5" fill="#8B9DFF">'
          f'<animate attributeName="width" dur="{CYC}s" repeatCount="indefinite" values="0;0;{MX2-MX1-40};{MX2-MX1-40};0" keyTimes="{kt(0, s, e, e+.01, CYC)}"/>'
          f'<animate attributeName="opacity" dur="{CYC}s" repeatCount="indefinite" values="0;0;1;0;0" keyTimes="{kt(0, s, e, e+.2, CYC)}"/></rect>')

# hub: glow, rings, the plane
a(f'<circle cx="{HUB[0]}" cy="{HUB[1]}" r="150" fill="url(#hubglow)" opacity=".7"/>')
a(f'<circle class="ring" cx="{HUB[0]}" cy="{HUB[1]}" r="72" fill="none" stroke="#8B9DFF" stroke-width="1.5"/>')
a(f'<circle class="ring ring2" cx="{HUB[0]}" cy="{HUB[1]}" r="72" fill="none" stroke="#8B9DFF" stroke-width="1.5"/>')
a(f'<circle class="spin" cx="{HUB[0]}" cy="{HUB[1]}" r="88" fill="none" stroke="#8B9DFF" stroke-opacity=".35" stroke-width="1.5" stroke-dasharray="2 10"/>')
a(f'<circle cx="{HUB[0]}" cy="{HUB[1]}" r="72" fill="#14152a" stroke="#8B9DFF" stroke-opacity=".6" stroke-width="2"/>')
plane = """<path fill="url(#wing)" d="M248 196 C200 186 140 196 92 232 C70 249 56 272 52 296 C51 304 58 307 64 302 C76 291 90 287 104 288 C116 280 130 280 142 284 C154 276 170 276 182 281 C200 272 222 270 248 274 Z"/>
<path fill="url(#wing)" d="M264 196 C312 186 372 196 420 232 C442 249 456 272 460 296 C461 304 454 307 448 302 C436 291 422 287 408 288 C396 280 382 280 370 284 C358 276 342 276 330 281 C312 272 290 270 264 274 Z"/>
<path fill="url(#wing)" d="M256 350 C236 352 214 364 202 384 C198 392 204 398 212 396 C226 392 238 396 246 404 C250 408 262 408 266 404 C274 396 286 392 300 396 C308 398 314 392 310 384 C298 364 276 352 256 350 Z"/>
<path fill="url(#body)" d="M256 138 C267 138 271 156 271 176 L271 360 C271 374 266 384 256 384 C246 384 241 374 241 360 L241 176 C241 156 245 138 256 138 Z"/>
<rect x="228" y="131" width="60" height="7" rx="3.5" fill="#E4E8FF"/>"""
a(f'<g transform="translate({HUB[0]} {HUB[1]+6}) scale(.27) translate(-256 -270)">{plane}'
  f'<rect x="228" y="131" width="60" height="7" rx="3.5" fill="#fff"><animate attributeName="opacity" values="1;.2;1" dur=".3s" repeatCount="indefinite"/></rect></g>')
a(f'<text class="m" x="{HUB[0]}" y="{HUB[1]+118}" text-anchor="middle" font-size="14" letter-spacing="4" fill="#C3CCFF">MELLI</text>')

# decision captions under the hub, one per request
reasons = ["→ Gaming-PC · model loaded, idle", "→ Mac Studio · right size, 2× faster", "→ Gaming-PC · medium task, 1 running",
           "→ Mini-PC · speech goes to Whisper", "→ Mac Studio · Gaming-PC is full"]
for (ci, mi, t0), r in zip(reqs, reasons):
    a(f'<text class="m" x="{HUB[0]}" y="{HUB[1]+146}" text-anchor="middle" font-size="14" fill="#8B8B93" opacity="0">{r}'
      f'<animate attributeName="opacity" dur="{CYC}s" repeatCount="indefinite" values="0;0;1;1;0;0" keyTimes="{kt(0, t0+.62, t0+.74, t0+1.26, t0+1.38, CYC)}"/></text>')


# flying dots
def dot(path, s, e, grad, reverse=False, r=9):
    kp = "1;1;0;0" if reverse else "0;0;1;1"
    return (f'<circle r="{r}" fill="url(#{grad})" opacity="0">'
            f'<animateMotion dur="{CYC}s" repeatCount="indefinite" path="{path}" keyPoints="{kp}" keyTimes="{kt(0, s, e, CYC)}" calcMode="spline" keySplines="0 0 1 1;.4 0 .2 1;0 0 1 1"/>'
            f'<animate attributeName="opacity" dur="{CYC}s" repeatCount="indefinite" values="0;0;1;1;0;0" keyTimes="{kt(0, s, s+.08, e-.08, e, CYC)}"/></circle>')


for (ci, mi, t0) in reqs:
    a(dot(cpath(ci), t0, t0 + .75, "dot"))
    a(dot(mpath(mi), t0 + .8, t0 + 1.45, "dot"))
    a(dot(mpath(mi), t0 + 2.7, t0 + 3.35, "dotok", True))
    a(dot(cpath(ci), t0 + 3.4, t0 + 4.15, "dotok", True))

# footer strip: what speaks to Melli
a(f'<text class="m" x="800" y="{H-34}" text-anchor="middle" font-size="14" letter-spacing="1" fill="#6E6E78">LM Studio · Ollama · llama.cpp · vLLM · Whisper   —   OpenAI and Anthropic API behind one URL</text>')
a("</svg>")

svg = "\n".join(out)
p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hero.svg")
open(p, "w").write(svg)
print(p, len(svg) // 1024, "KB")
