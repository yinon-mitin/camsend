#!/usr/bin/env python3
"""Draws banner.png and banner.ru.png. Needs rsvg-convert and JetBrains Mono."""
import subprocess
from pathlib import Path

PAPER, INK, BLUE, MUTED, LINE = "#FFFCF0", "#100F0F", "#205EA6", "#6F6E69", "#CECDC3"
TEXT = {
    "banner.png": ("Your Mac mini converts.", "Your laptop stays free.", "laptop", "Mac mini", "MB"),
    "banner.ru.png": ("Конвертирует Mac mini.", "Ноутбук свободен.", "ноутбук", "Mac mini", "МБ"),
}
FRAME, GAP = 13, 5      # one film frame stands for 10 MB of the clip in the demo


def film(x, y, megabytes, colour):
    count = round(megabytes / 10)
    return "".join(f'<rect x="{x + i * (FRAME + GAP)}" y="{y}" width="{FRAME}" height="26" rx="2.5" fill="{colour}"/>'
                   for i in range(count))


def banner(first, second, laptop, mini, unit):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 380" font-family="JetBrainsMono Nerd Font">
<rect width="1200" height="380" rx="18" fill="{PAPER}"/>
<rect x="1.5" y="1.5" width="1197" height="377" rx="17" fill="none" stroke="{BLUE}" stroke-width="3"/>
<text x="64" y="168" font-size="78" font-weight="bold" letter-spacing="-3" fill="{INK}">CamSend</text>
<text x="66" y="224" font-size="23" fill="{INK}">{first}</text>
<text x="66" y="258" font-size="23" fill="{BLUE}">{second}</text>
<g fill="none" stroke="{INK}" stroke-width="4" stroke-linejoin="round" stroke-linecap="round">
  <rect x="566" y="152" width="112" height="74" rx="7"/><path d="M548 240 H696"/>
  <rect x="1026" y="166" width="104" height="60" rx="14"/><path d="M1050 240 H1106"/>
</g>
<circle cx="1108" cy="206" r="4" fill="{BLUE}"/>
<text x="622" y="276" font-size="17" text-anchor="middle" fill="{MUTED}">{laptop}</text>
<text x="1078" y="276" font-size="17" text-anchor="middle" fill="{MUTED}">{mini}</text>
<g fill="none" stroke="{LINE}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
  <path d="M622 130 V104 Q622 90 636 90 H706 M994 90 H1064 Q1078 90 1078 104 V140 M1068 130 L1078 142 L1088 130"/>
  <path d="M1078 296 V304 Q1078 318 1064 318 H994 M786 318 H636 Q622 318 622 304 V296 M612 306 L622 294 L632 306"/>
</g>
{film(716, 77, 150, INK)}
<text x="850" y="62" font-size="17" text-anchor="middle" fill="{MUTED}">150 {unit}</text>
{film(876, 305, 65, BLUE)}
<text x="866" y="324" font-size="17" text-anchor="end" fill="{BLUE}">65 {unit}</text>
</svg>'''


for name, words in TEXT.items():
    subprocess.run(["rsvg-convert", "-w", "2400", "-o", str(Path(__file__).with_name(name))],
                   input=banner(*words).encode(), check=True)
