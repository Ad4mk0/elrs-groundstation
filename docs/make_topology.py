#!/usr/bin/env python3
"""Draw docs/topology.png."""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

FG, MUTED, BLUE, RED = "#1f2937", "#6b7280", "#0369a1", "#b91c1c"
fig, ax = plt.subplots(figsize=(13, 5), dpi=150)
ax.set(xlim=(0, 26), ylim=(0, 10))
ax.axis("off")


def block(x, y, w, h, title, lines):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=0.25",
                                fc="#f8fafc", ec=FG, lw=1.5))
    ax.text(x + w / 2, y + h - 0.6, title, ha="center", va="center",
            weight="bold", size=12, color=FG)
    for i, t in enumerate(lines):
        ax.text(x + w / 2, y + h - 1.35 - i * 0.6, t, ha="center", va="center",
                size=10, color=MUTED)


def arrow(x0, y0, x1, y1, color, label, ly):
    ax.add_patch(FancyArrowPatch((x0, y0), (x1, y1), arrowstyle="-|>",
                                 mutation_scale=16, lw=2, color=color))
    ax.text((x0 + x1) / 2, ly, label, ha="center", va="center", size=9.5, color=color)


block(0.3, 5.8, 5.2, 2.8, "RadioMaster Pocket", ["sticks, arm, mode,", "takeover switch"])
block(0.3, 1.6, 5.2, 2.8, "Neural net", ["roll, pitch, throttle,", "yaw only (stub today)"])
block(8.5, 3.2, 5.0, 3.8, "PC app", ["takeover + safety", "100 Hz", "Pocket lost: silent"])
block(16.0, 3.5, 4.2, 3.2, "XR1 Nano", ["ELRS 3.6.x", "transmitter"])
block(22.3, 3.5, 3.4, 3.2, "Drone", ["ELRS 3.5.4", "own failsafe"])
arrow(5.5, 7.2, 8.5, 6.1, RED, "USB joystick", 7.5)
arrow(5.5, 3.0, 8.5, 4.1, BLUE, "4 sticks", 2.7)
arrow(13.5, 5.1, 16.0, 5.1, BLUE, "CP2102", 5.6)
arrow(20.2, 5.1, 22.3, 5.1, BLUE, "radio", 5.6)
ax.text(13, 0.6, "Pilot takeover depends on the PC. If it dies, the drone's own failsafe is the backup.",
        ha="center", size=11, color=RED)
out = Path(__file__).with_name("topology.png")
fig.savefig(out, bbox_inches="tight", facecolor="white")
print("wrote", out)
