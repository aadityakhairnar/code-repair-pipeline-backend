"""
Render the Code-Repair Pipeline graph using matplotlib only.

Usage:
    python visualize_graph.py          # shows the diagram in a window
    python visualize_graph.py --save   # also saves pipeline_graph.png

Requires:  pip install matplotlib
"""

from __future__ import annotations
import argparse
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.patches import FancyBboxPatch


# ── Layout: (x, y) in data coordinates ─────────────────────────────────────
POSITIONS: dict[str, tuple[float, float]] = {
    "START":           (4.0, 10.0),
    "arjun_init":      (4.0,  9.0),
    "priya_diagnose":  (4.0,  7.8),
    "rohan_implement": (4.0,  6.6),
    "sneha_test":      (4.0,  5.4),
    "vikram_review":   (4.0,  4.2),
    "arjun_route":     (4.0,  3.0),
    "sandbox_run":     (7.5,  6.0),
    "END":             (4.0,  1.8),
}

LABELS: dict[str, str] = {
    "START":           "START",
    "arjun_init":      "arjun_init\ncoordinator – phase 1",
    "priya_diagnose":  "priya_diagnose\ndiagnose",
    "rohan_implement": "rohan_implement\npatch",
    "sneha_test":      "sneha_test\ntest",
    "vikram_review":   "vikram_review\nreview",
    "arjun_route":     "arjun_route\ncoordinator – route",
    "sandbox_run":     "sandbox_run\nshared tool node",
    "END":             "END",
}

COLORS: dict[str, str] = {
    "START":           "#585b70",
    "arjun_init":      "#89b4fa",
    "priya_diagnose":  "#a6e3a1",
    "rohan_implement": "#f38ba8",
    "sneha_test":      "#fab387",
    "vikram_review":   "#cba6f7",
    "arjun_route":     "#89b4fa",
    "sandbox_run":     "#f9e2af",
    "END":             "#585b70",
}

# node half-widths and half-heights for arrow clipping
NW, NH = 1.1, 0.38   # normal agents
SW, SH = 1.1, 0.38   # sandbox same size


def _clip(x0: float, y0: float, x1: float, y1: float,
          node: str) -> tuple[float, float]:
    """Shift (x1,y1) back to the border of `node`'s bounding box."""
    nx, ny = POSITIONS[node]
    hw = SW if node == "sandbox_run" else NW
    hh = SH
    dx, dy = x1 - x0, y1 - y0
    if dx == 0 and dy == 0:
        return x1, y1
    # find t such that the point just touches the box
    ts = []
    if dx != 0:
        ts += [( hw - (x1 - nx)) / (-dx), (-hw - (x1 - nx)) / (-dx)]
    if dy != 0:
        ts += [( hh - (y1 - ny)) / (-dy), (-hh - (y1 - ny)) / (-dy)]
    t = min((t for t in ts if t >= 0), default=0)
    return x1 + t * dx, y1 + t * dy


def draw_arrow(ax: plt.Axes,
               src: str, dst: str,
               label: str = "",
               color: str = "#a6adc8",
               dashed: bool = False,
               offset_x: float = 0.0,
               offset_y: float = 0.0,
               label_offset: tuple[float, float] = (0.0, 0.0)) -> None:
    x0, y0 = POSITIONS[src]
    x1, y1 = POSITIONS[dst]

    # apply manual offsets so multiple edges don't overlap
    x0 += offset_x; x1 += offset_x
    y0 += offset_y; y1 += offset_y

    ex, ey = _clip(x0, y0, x1, y1, dst)

    style = "dashed" if dashed else "solid"
    ax.annotate(
        "",
        xy=(ex, ey), xytext=(x0, y0),
        arrowprops=dict(
            arrowstyle="-|>",
            color=color,
            lw=1.4,
            linestyle=style,
            connectionstyle="arc3,rad=0.0",
        ),
    )
    if label:
        mx = (x0 + ex) / 2 + label_offset[0]
        my = (y0 + ey) / 2 + label_offset[1]
        ax.text(mx, my, label, fontsize=6.5, color=color,
                ha="center", va="center",
                bbox=dict(boxstyle="round,pad=0.15", fc="#1e1e2e", ec="none", alpha=0.85))


def draw_node(ax: plt.Axes, name: str) -> None:
    x, y   = POSITIONS[name]
    color  = COLORS[name]
    label  = LABELS[name]
    is_term = name in ("START", "END")

    if is_term:
        box = FancyBboxPatch((x - NW, y - NH), 2 * NW, 2 * NH,
                             boxstyle="round,pad=0.15",
                             linewidth=1.5, edgecolor="#9399b2",
                             facecolor=color, zorder=3)
    else:
        box = FancyBboxPatch((x - NW, y - NH), 2 * NW, 2 * NH,
                             boxstyle="round,pad=0.1",
                             linewidth=1.5, edgecolor="#313244",
                             facecolor=color, zorder=3)
    ax.add_patch(box)

    fc = "#cdd6f4" if is_term else "#1e1e2e"
    ax.text(x, y, label, fontsize=8, color=fc,
            ha="center", va="center", zorder=4,
            fontweight="bold" if is_term else "normal",
            linespacing=1.4)


def build_figure() -> plt.Figure:
    fig, ax = plt.subplots(figsize=(13, 11))
    fig.patch.set_facecolor("#1e1e2e")
    ax.set_facecolor("#1e1e2e")
    ax.set_xlim(0.5, 10.5)
    ax.set_ylim(1.0, 10.8)
    ax.axis("off")
    ax.set_title("Code-Repair Pipeline", color="#cdd6f4",
                 fontsize=14, fontweight="bold", pad=12)

    # ── Draw edges FIRST (behind nodes) ─────────────────────────────────────

    # main forward flow
    draw_arrow(ax, "START",          "arjun_init")
    draw_arrow(ax, "arjun_init",     "priya_diagnose")
    draw_arrow(ax, "priya_diagnose", "rohan_implement", label="no sandbox",   label_offset=(-0.55, 0))
    draw_arrow(ax, "rohan_implement","sneha_test",       label="no sandbox",   label_offset=(-0.55, 0))
    draw_arrow(ax, "sneha_test",     "vikram_review",    label="no sandbox",   label_offset=(-0.55, 0))
    draw_arrow(ax, "vikram_review",  "arjun_route",      label="no sandbox",   label_offset=(-0.55, 0))
    draw_arrow(ax, "arjun_route",    "END")

    # agent → sandbox (right side)
    draw_arrow(ax, "priya_diagnose",  "sandbox_run", label="sandbox_request set",
               color="#f9e2af", label_offset=(0.2, 0.15))
    draw_arrow(ax, "rohan_implement", "sandbox_run", label="sandbox_request set",
               color="#f9e2af", label_offset=(0.2, 0.15))
    draw_arrow(ax, "sneha_test",      "sandbox_run", label="sandbox_request set",
               color="#f9e2af", label_offset=(0.2, -0.15))
    draw_arrow(ax, "vikram_review",   "sandbox_run", label="sandbox_request set",
               color="#f9e2af", label_offset=(0.2, -0.15))

    # sandbox → back to agents (dashed, offset slightly right)
    draw_arrow(ax, "sandbox_run", "priya_diagnose",  label="caller=priya",
               color="#585b70", dashed=True, label_offset=(0.5, 0.12))
    draw_arrow(ax, "sandbox_run", "rohan_implement", label="caller=rohan",
               color="#585b70", dashed=True, label_offset=(0.5, 0.12))
    draw_arrow(ax, "sandbox_run", "sneha_test",      label="caller=sneha",
               color="#585b70", dashed=True, label_offset=(0.5, -0.12))
    draw_arrow(ax, "sandbox_run", "vikram_review",   label="caller=vikram",
               color="#585b70", dashed=True, label_offset=(0.5, -0.12))

    # arjun_route retries (dashed, left side)
    draw_arrow(ax, "arjun_route", "rohan_implement", label="retry_same / retry_different",
               color="#f38ba8", dashed=True, offset_x=-0.25, label_offset=(-1.0, 0))
    draw_arrow(ax, "arjun_route", "priya_diagnose",  label="rediagnose",
               color="#a6e3a1", dashed=True, offset_x=-0.45, label_offset=(-1.1, 0))

    # ── Draw nodes ON TOP ────────────────────────────────────────────────────
    for name in POSITIONS:
        draw_node(ax, name)

    # ── Legend ───────────────────────────────────────────────────────────────
    legend_items = [
        mpatches.Patch(color="#89b4fa", label="arjun  – coordinator"),
        mpatches.Patch(color="#a6e3a1", label="priya  – diagnose"),
        mpatches.Patch(color="#f38ba8", label="rohan  – patch"),
        mpatches.Patch(color="#fab387", label="sneha  – test"),
        mpatches.Patch(color="#cba6f7", label="vikram – review"),
        mpatches.Patch(color="#f9e2af", label="sandbox_run – shared tool"),
    ]
    ax.legend(handles=legend_items, loc="lower left",
                    framealpha=0.15, facecolor="#313244",
                    edgecolor="#45475a", fontsize=8,
                    labelcolor="#cdd6f4")

    plt.tight_layout()
    return fig


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--save", action="store_true", help="Save as pipeline_graph.png")
    args = parser.parse_args()

    fig = build_figure()

    if args.save:
        fig.savefig("pipeline_graph.png", dpi=150, bbox_inches="tight",
                    facecolor=fig.get_facecolor())
        print("Saved pipeline_graph.png")

    plt.show()


if __name__ == "__main__":
    main()
