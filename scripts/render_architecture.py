"""Architecture diagram for the prior-auth API README.

Muted cool palette, generous spacing, no overlapping text. If this
renders badly, the README's ASCII diagram stands on its own — delete
this PNG and the reference to it.
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

W, H = 1200, 760
NAVY = "#1F3350"
STEEL = "#5B7FA6"
STEEL_BG = "#E9F0F7"
SAGE = "#5E8A6E"
SAGE_BG = "#E8F1EA"
LAV = "#7E739F"
LAV_BG = "#EFECF6"
TAN = "#B07F4E"
TAN_BG = "#F6EEE3"
INK = "#22303F"
MUTED = "#5A6B7D"
BORDER = "#C9D4DF"

fig = plt.figure(figsize=(12, 7.6), dpi=100)
ax = fig.add_axes([0, 0, 1, 1])
ax.set_xlim(0, W)
ax.set_ylim(0, H)
ax.axis("off")
ax.add_patch(plt.Rectangle((0, 0), W, H, facecolor="white", edgecolor="none"))


def box(x, y, w, h, face, edge, lw=1.8, r=14, z=2):
    p = FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={r}",
                       facecolor=face, edgecolor=edge, linewidth=lw, zorder=z)
    ax.add_patch(p)
    return p


def text(x, y, s, size=14, color=INK, weight="normal", ha="center", va="center", z=3):
    ax.text(x, y, s, fontsize=size, color=color, weight=weight,
            ha=ha, va=va, family="DejaVu Sans", zorder=z)


def arrow(x1, y1, x2, y2, color=STEEL, lw=2.0, z=2):
    ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>",
                                 mutation_scale=16, linewidth=lw, color=color, zorder=z))


text(600, 724, "Prior Authorization API — Architecture", size=26, color=NAVY, weight="bold")
text(600, 688, "Rules live in services. Routers only do HTTP.", size=15, color=MUTED)

# Layer 1 — callers
box(240, 570, 720, 96, "white", BORDER, lw=1.6)
text(600, 646, "CALLERS", size=13, color=MUTED, weight="bold")
text(600, 616, "Member  ·  Provider office  ·  Reviewer  ·  Admin", size=15, color=INK)
text(600, 592, "Bearer <user_id>:<role>  —  fake token, real role check", size=12, color=MUTED)
arrow(600, 570, 600, 558, color=STEEL)

# Layer 2 — routers
box(180, 452, 840, 104, STEEL_BG, STEEL, lw=1.8)
text(600, 532, "FASTAPI ROUTERS  —  HTTP only", size=15, color=STEEL, weight="bold")
text(600, 500, "requests  ·  queue  ·  admin  ·  support", size=14, color=INK)
text(600, 474, "parse body  →  check role  →  call a service  →  serialize", size=12, color=MUTED)
arrow(600, 452, 600, 442, color=SAGE)

# Layer 3 — services
box(180, 288, 840, 154, SAGE_BG, SAGE, lw=1.8)
text(600, 418, "SERVICES  —  the rules live here", size=15, color=SAGE, weight="bold")
text(600, 386, "submissions: validation + actionable errors", size=13, color=INK)
text(600, 362, "review: queue · claim · reassign · decide (final)", size=13, color=INK)
text(600, 338, "visibility: who sees what  ·  support: find failed attempts", size=13, color=INK)
text(600, 314, "audit: every step appended, never edited", size=13, color=INK)
arrow(600, 288, 600, 276, color=LAV)

# Layer 4 — models + DB
box(180, 140, 840, 136, LAV_BG, LAV, lw=1.8)
text(600, 252, "SQLALCHEMY MODELS  —  one code path, two databases", size=15, color=LAV, weight="bold")
text(600, 218, "requests · procedures · audit events · attempts · coverage", size=13, color=INK)
text(600, 194, "PostgreSQL in docker-compose  ·  SQLite file locally", size=13, color=INK)
text(600, 170, "SQLite in-memory for tests (same models, no Docker)", size=13, color=INK)

# Side annotations
text(120, 504, "no business\nrules here", size=11, color=MUTED, ha="center")
text(1080, 370, "one file\nper rule", size=11, color=MUTED, ha="center")

# Footer strip — no name, no stats, just a thin rule
ax.add_patch(plt.Rectangle((0, 0), W, 22, facecolor=NAVY, edgecolor="none", zorder=2))
ax.add_patch(plt.Rectangle((0, 22), W, 2, facecolor=TAN, edgecolor="none", zorder=2))

plt.savefig("/home/hatch/workspace/prior-auth-api/docs/architecture.png",
            dpi=100, facecolor="white")
print("saved")
