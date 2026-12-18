#!/usr/bin/env python3
"""Draw the elrs-groundstation data-flow topology as a PNG.

Same hand-rolled matplotlib style as the c5vrx-groundstation schematic.
"""

import os
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
from matplotlib.lines import Line2D

FG = "#1f2937"
MUTED = "#6b7280"
ACCENT = "#0ea5e9"       # TX path (PC → drone)
RX_COLOR = "#16a34a"     # RX path (drone → PC)
WARN = "#dc2626"         # kill/safety
BG = "#ffffff"

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 10,
    "axes.linewidth": 0,
})

fig, ax = plt.subplots(figsize=(13, 7.5), dpi=180)
ax.set_xlim(0, 26)
ax.set_ylim(0, 15)
ax.set_aspect("equal")
ax.set_facecolor(BG)
fig.patch.set_facecolor(BG)
ax.axis("off")


def block(x, y, w, h, title, lines=None, title_color=FG, edge=FG):
    box = FancyBboxPatch((x, y), w, h,
                         boxstyle="round,pad=0.05,rounding_size=0.25",
                         facecolor="#f8fafc", edgecolor=edge, lw=1.5, zorder=1)
    ax.add_patch(box)
    ax.text(x + w/2, y + h - 0.45, title, ha="center", va="top",
            fontsize=11, fontweight="bold", color=title_color)
    if lines:
        for i, ln in enumerate(lines):
            ax.text(x + w/2, y + h - 1.05 - i*0.45, ln, ha="center", va="top",
                    fontsize=9, color=MUTED)


def arrow(x0, y0, x1, y1, color=FG, lw=2.0, text=None, text_above=True):
    arr = FancyArrowPatch((x0, y0), (x1, y1),
                           arrowstyle="-|>", mutation_scale=16,
                           color=color, lw=lw, shrinkA=4, shrinkB=4, zorder=3)
    ax.add_patch(arr)
    if text:
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        dy = 0.35 if text_above else -0.35
        ax.text(mx, my + dy, text, ha="center",
                va="bottom" if text_above else "top",
                fontsize=9, color=color, fontweight="bold")


# ---- title ----
ax.text(13.0, 14.3, "elrs-groundstation — control-arbiter data flow",
        ha="center", va="bottom", fontsize=13.5, fontweight="bold", color=FG)
ax.text(13.0, 14.0,
        "Phase 1 · XR1 Nano ELRS over CP2102 UART · observe-only until --allow-tx",
        ha="center", va="top", fontsize=10, color=MUTED, style="italic")

# ---- input lane (top-left): game controller ----
block(0.3, 10.5, 5.5, 2.3, "Game controller",
      lines=["evdev (Linux)", "pygame (macOS)", "human override + kill"])

# ---- input lane (bottom-left): NN stub ----
block(0.3, 5.5, 5.5, 2.3, "nn_stub.py",
      lines=["failsafe values today", "ZMQ/TCP client later"])

# ---- arbiter (center) ----
block(8.0, 7.0, 6.0, 5.5, "Arbiter",
      lines=[
          "priority:",
          "  1. KILL (latched)",
          "  2. HUMAN_OVERRIDE",
          "  3. NN",
          "  4. FAILSAFE",
      ])

# ---- CRSF encoder/decoder (right of arbiter) ----
block(15.5, 7.5, 4.5, 4.5, "CRSF framer",
      lines=["0x16 encode (TX)", "0x14 decode (RX)", "CRC-8/DVB-S2"])

# ---- CP2102 + XR1 (right) ----
block(21.0, 7.0, 4.5, 5.5, "CP2102 → XR1 Nano",
      lines=["/dev/ttyUSB0", "420000 8N1", "10c4:ea60"])

# ---- TUI HUD (bottom-right) ----
block(14.5, 1.0, 11.0, 3.5, "TUI HUD (textual)",
      lines=["status bar · link stats · channel bars · log",
             "keys: q/space/k/K/t/n/?"])

# ---- arrows ----
# controller → arbiter
arrow(5.8, 11.5, 8.0, 10.5, color=WARN, text="axes + buttons", text_above=True)
# NN → arbiter
arrow(5.8, 6.7, 8.0, 8.0, color=ACCENT, text="16 ch (stub)", text_above=False)

# arbiter → CRSF encoder
arrow(14.0, 9.8, 15.5, 9.8, color=ACCENT, text="16 ch", text_above=True)

# CRSF → UART (TX)
arrow(20.0, 10.0, 21.0, 10.0, color=ACCENT, text="RC_CHANNELS", text_above=True)

# UART → CRSF (RX)
arrow(21.0, 8.5, 20.0, 8.5, color=RX_COLOR, text="LINK_STATS", text_above=False)

# CRSF decoder → HUD (status update)
arrow(17.5, 7.5, 17.5, 4.5, color=RX_COLOR, text="parsed frames", text_above=True)

# arbiter → HUD (source + kill state)
arrow(11.0, 7.0, 16.0, 4.5, color=FG, text="source · kill · fps", text_above=False)

# ---- legend ----
ax.text(0.3, 3.8, "lanes", fontsize=10, fontweight="bold", color=FG)
ax.add_line(Line2D([0.3, 1.5], [3.3, 3.3], color=ACCENT, lw=2.5))
ax.text(1.7, 3.3, "PC → drone (TX)", va="center", fontsize=9, color=FG)
ax.add_line(Line2D([0.3, 1.5], [2.7, 2.7], color=RX_COLOR, lw=2.5))
ax.text(1.7, 2.7, "drone → PC (RX / telemetry)", va="center", fontsize=9, color=FG)
ax.add_line(Line2D([0.3, 1.5], [2.1, 2.1], color=WARN, lw=2.5))
ax.text(1.7, 2.1, "human override / kill — always wins", va="center", fontsize=9, color=FG)

# ---- safety note ----
ax.text(0.3, 0.9, "Safety:", fontsize=10, fontweight="bold", color=WARN)
ax.text(1.4, 0.9,
        "TX is gated behind --allow-tx and the `t` toggle. "
        "Kill latches and only clears via `K`. Any input-source stall → FAILSAFE "
        "(throttle min, sticks centered, kill HIGH, arm LOW).",
        fontsize=8.5, color=FG, va="top")

out = "/home/adam/Documents/drones/elrs-groundstation/docs/topology.png"
os.makedirs(os.path.dirname(out), exist_ok=True)
fig.savefig(out, dpi=180, bbox_inches="tight", facecolor=BG)
print("wrote", out)
