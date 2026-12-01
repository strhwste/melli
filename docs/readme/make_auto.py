"""Builds docs/readme/auto.svg: an animated terminal showing how `model: "auto"` explains its choice (CSS only, loops).
The text is the explanation format Melli stores per request (Statistik → click a request).  Run: python3 docs/readme/make_auto.py"""
import os
from html import escape

W, H, CYC = 1000, 380, 12
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"
# (delay s, typed?, [(text, colour)])
lines = [
    (0.3, True, [("$ ", "#3DDC97"), ('curl pool:4000/v1/chat/completions -d \'{"model": "auto", …}\'', "#EDEDEF")]),
    (2.6, False, [("Aufgabe eingestuft als ", "#8B8B93"), ("„mittel“", "#F5B946"), (" (82 % sicher, ~15000 Token, Werkzeuge)", "#8B8B93")]),
    (3.5, False, [("✓ gewählt:      ", "#3DDC97"), ("qwen3.5-9b", "#EDEDEF"), (" auf ", "#8B8B93"), ("DESKTOP", "#8B9DFF"), (" · Größenklasse mittel (passt), typisch 8 s", "#8B8B93")]),
    (4.4, False, [("· nicht gewählt: ", "#6E6E78"), ("qwen3.8-27b", "#EDEDEF"), (" auf ", "#8B8B93"), ("Wohnzimmer", "#8B9DFF"), (" · größer als nötig, 2 laufen (voll)", "#8B8B93")]),
    (5.3, False, [("· übergangen:    ", "#6E6E78"), ("inkling-2-mini", "#EDEDEF"), (" · fällt oft aus (80 % Fehler)", "#F2555A")]),
    (6.4, False, [("→ ", "#8B9DFF"), ("streamt von DESKTOP …", "#C3CCFF")]),
]
CH = 9.65  # approx. width of one monospace character at 16px

out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="So erklärt auto seine Wahl">']
css = [f".m{{font-family:{MONO};font-size:16px}}", "@media (prefers-reduced-motion:reduce){*{animation:none!important}}",
       f"@keyframes cur{{0%,49%{{opacity:1}}50%,100%{{opacity:0}}}}", ".cur{animation:cur 1s steps(1) infinite}"]
body = []
y0 = 100
for i, (d, typed, parts) in enumerate(lines):
    y = y0 + i * 40
    text = "".join(t for t, _ in parts)
    w = len(text) * CH + 10
    a0, a1 = d / CYC * 100, (d + (1.6 if typed else .35)) / CYC * 100
    end = (CYC - .6) / CYC * 100
    if typed:   # reveal with a stepped clip (typing) — the clip width grows in character steps
        css.append(f"@keyframes t{i}{{0%,{a0:.2f}%{{transform:scaleX(0)}}{a1:.2f}%,{end:.2f}%{{transform:scaleX(1)}}100%{{transform:scaleX(0)}}}}")
        css.append(f"#c{i} rect{{transform-box:fill-box;transform-origin:0 0;animation:t{i} {CYC}s steps({len(text)}) infinite}}")
        body.append(f'<clipPath id="c{i}"><rect x="40" y="{y-22}" height="32" width="{w:.0f}"/></clipPath>')
        g = f'<g clip-path="url(#c{i})">'
    else:
        css.append(f"@keyframes l{i}{{0%,{a0:.2f}%{{opacity:0;transform:translateX(-8px)}}{a1:.2f}%,{end:.2f}%{{opacity:1;transform:none}}100%{{opacity:0}}}}")
        css.append(f".l{i}{{animation:l{i} {CYC}s ease-out infinite}}")
        g = f'<g class="l{i}">'
    spans = "".join(f'<tspan fill="{c}">{escape(t)}</tspan>' for t, c in parts)
    body.append(f'{g}<text class="m" x="40" y="{y}" xml:space="preserve">{spans}</text></g>')

out.append("<style>" + "".join(css) + "</style>")
out.append(f'<rect width="{W}" height="{H}" rx="14" fill="#0E0E11"/><rect x=".5" y=".5" width="{W-1}" height="{H-1}" rx="14" fill="none" stroke="#26262c"/>')
out.append(f'<rect width="{W}" height="44" rx="14" fill="#151519"/><rect y="30" width="{W}" height="14" fill="#151519"/><path d="M0 44H{W}" stroke="#26262c"/>')
out.append('<circle cx="26" cy="22" r="6.5" fill="#F2555A"/><circle cx="48" cy="22" r="6.5" fill="#F5B946"/><circle cx="70" cy="22" r="6.5" fill="#3DDC97"/>')
out.append(f'<text class="m" x="{W/2}" y="27" text-anchor="middle" fill="#6E6E78" font-size="13">model: "auto" · warum diese Maschine?</text>')
out += body
out.append(f'<rect class="cur" x="40" y="{y0 + len(lines)*40 - 18}" width="10" height="20" fill="#8B9DFF"/>')
out.append("</svg>")
p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "auto.svg")
open(p, "w").write("\n".join(out))
print(p)
