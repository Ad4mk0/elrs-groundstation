#!/usr/bin/env python3
"""Draw docs/wiring.png: CP2102 USB-UART adapter to XR1 Nano."""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, FancyBboxPatch, Rectangle

FG, MUTED, WARN = "#1f2937", "#6b7280", "#b91c1c"
RED, BLACK, GREEN, BLUE = "#dc2626", "#111827", "#15803d", "#1d4ed8"

fig, ax = plt.subplots(figsize=(14, 8.4), dpi=150)
ax.set(xlim=(0, 28), ylim=(0, 16.8))
ax.set_aspect("equal")
ax.axis("off")


def text(x, y, s, size=11, color=FG, ha="center", weight="normal"):
    ax.text(x, y, s, size=size, color=color, ha=ha, va="center", weight=weight)


def board(x, y, w, h, title, sub):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=0.3",
                                fc="#f8fafc", ec=FG, lw=2))
    text(x + w / 2, y + h - 0.75, title, 15, weight="bold")
    text(x + w / 2, y + h - 1.5, sub, 10.5, MUTED)


text(14, 16.2, "CP2102 to XR1 Nano wiring", 18, weight="bold")
text(14, 15.4, "TX goes to RX, and RX goes to TX. Follow the printed labels: pad order differs between boards.",
     11.5, MUTED)

board(3.6, 5.2, 6.6, 9.2, "CP2102", "USB-UART adapter")
board(17.8, 5.2, 6.6, 9.2, "XR1 Nano", "ELRS 3.6.x transmitter")

# USB to the PC
ax.add_patch(Rectangle((2.5, 8.6), 1.1, 1.8, fc="#d1d5db", ec=FG, lw=1.5))
ax.plot([0.4, 2.5], [9.5, 9.5], color=FG, lw=5, solid_capstyle="butt")
text(1.35, 10.2, "USB", 11, weight="bold")
text(1.35, 8.8, "to PC", 10.5, MUTED)

# Wires: y, colour, left pin, right pad, label, direction
L, R = 10.2, 17.8
for y, c, a, b, label, way in (
        (11.8, RED, "5V", "5V", "5 V power", 1),
        (10.0, BLACK, "GND", "GND", "ground", 0),
        (8.2, GREEN, "TXD", "RX", "commands to the XR1", 1),
        (6.4, BLUE, "RXD", "TX", "replies and link quality", -1)):
    ax.plot([L, R], [y, y], color=c, lw=3.5, zorder=2, solid_capstyle="butt")
    for x in (L, R):
        ax.add_patch(Circle((x, y), 0.27, fc="#fbbf24", ec=FG, lw=1.5, zorder=4))
    text(L - 0.6, y, a, 14, ha="right", weight="bold")
    text(R + 0.6, y, b, 14, ha="left", weight="bold")
    text(14, y + 0.48, label, 11, c)
    if way:
        ax.annotate("", (14 + 0.45 * way, y), (14 - 0.45 * way, y), zorder=5,
                    arrowprops=dict(arrowstyle="-|>", color=c, lw=0, mutation_scale=28))

# Boot button on GPIO9
ax.add_patch(Rectangle((21.9, 6.0), 1.5, 1.1, fc="#e5e7eb", ec=FG, lw=1.5))
ax.add_patch(Circle((22.65, 6.55), 0.32, fc="#9ca3af", ec=FG, lw=1.2))
text(22.65, 7.95, "BOOT", 11, weight="bold")
text(22.65, 7.45, "GPIO9", 9.5, MUTED)

# Antenna
ax.plot([24.4, 26.2, 26.2], [12.0, 12.0, 13.4], color=FG, lw=2)
ax.plot([25.6, 26.2, 26.8], [14.2, 13.4, 14.2], color=FG, lw=2)
ax.plot([26.2, 26.2], [13.4, 14.2], color=FG, lw=2)
text(26.2, 11.35, "antenna", 11, weight="bold")
text(26.2, 10.8, "fit it first", 10.5, WARN)

for x, title, lines in (
        (1.0, "Before power", ["Antenna fitted, drone off.", "Check 5V and GND twice:",
                               "swapping them can kill the XR1."]),
        (10.2, "Normal use", ["Plug in without touching BOOT.", "Serial: 115200 baud, 8N1.",
                              "It transmits once the PC talks to it."]),
        (19.4, "To flash firmware", ["Hold BOOT while plugging in USB,", "wait 2 seconds, then let go.",
                                     "Replug without BOOT afterwards."])):
    ax.add_patch(FancyBboxPatch((x, 0.5), 7.8, 3.6, boxstyle="round,pad=0,rounding_size=0.2",
                                fc="white", ec="#cbd5e1", lw=1.2))
    text(x + 0.4, 3.45, title, 12, WARN if x < 2 else FG, "left", "bold")
    for i, s in enumerate(lines):
        text(x + 0.4, 2.65 - i * 0.7, s, 10.5, FG, "left")

out = Path(__file__).with_name("wiring.png")
fig.savefig(out, bbox_inches="tight", facecolor="white")
print("wrote", out)
