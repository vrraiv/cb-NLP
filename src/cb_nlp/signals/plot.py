"""Chart of the cross-bank panel: each bank's stance beside the other banks' mean.

uv run python -m cb_nlp.signals.plot            # statements -> docs/figures/
uv run python -m cb_nlp.signals.plot deliberation
"""

from __future__ import annotations

import sys

import pandas as pd

from cb_nlp.paths import ROOT
from cb_nlp.signals import panel

FIGURES = ROOT / "docs" / "figures"
BANK, OTHERS = "#257de0", "#f47230"  # a pair checked for colour-blind separation
INK, MUTED, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
NAMES = {
    "banxico": "Banco de México", "boc": "Bank of Canada", "boe": "Bank of England",
    "boj": "Bank of Japan", "bok": "Bank of Korea", "ecb": "ECB", "fed": "Federal Reserve",
    "norges": "Norges Bank", "rba": "Reserve Bank of Australia", "rbi": "Reserve Bank of India",
    "snb": "Swiss National Bank",
}  # fmt: skip
TITLES = {
    "statement": "policy statements",
    "deliberation": "minutes (Bank of Japan: Summary of Opinions)",
    "pressconf": "press-conference opening statements",
}


def draw(table: pd.DataFrame, series: str):
    """Small multiples, one per bank: ``z_full`` and the other banks' mean, by month."""
    import matplotlib.pyplot as plt

    rows = table[table["series"] == series]
    banks = [b for b in NAMES if rows.loc[rows["bank"] == b, "z_full"].notna().any()]
    cols = 3
    n_rows = -(-len(banks) // cols)
    fig, axes = plt.subplots(
        n_rows, cols, figsize=(11, 2.3 * n_rows + 1.3), sharex=True, sharey=True
    )
    plt.rcParams["font.family"] = ["Segoe UI", "DejaVu Sans", "sans-serif"]
    for ax, bank in zip(axes.flat, banks, strict=False):
        mine = rows[rows["bank"] == bank]
        ax.axhline(0, color=AXIS, linewidth=1)
        ax.plot(mine["date"], mine["others_full"], color=OTHERS, linewidth=1.5)
        ax.plot(mine["date"], mine["z_full"], color=BANK, linewidth=2)
        ax.set_title(NAMES[bank], loc="left", fontsize=10, color=INK, pad=4)
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(colors=MUTED, labelsize=8, length=0)
        for side in ax.spines.values():
            side.set_visible(False)
        ax.set_ylim(-3.5, 3.5)
        ax.set_yticks([-2, 0, 2])
    for i, ax in enumerate(axes.flat):
        if i >= len(banks):
            ax.set_visible(False)
        elif i + cols >= len(banks):  # the last panel of its column carries the years
            ax.tick_params(labelbottom=True)
    height = fig.get_size_inches()[1]
    fig.suptitle(
        f"How hawkish each bank sounds, against the other banks: {TITLES[series]}",
        x=0.01, y=1 - 0.12 / height, ha="left", va="top", fontsize=13, color=INK,
        fontweight="bold",
    )  # fmt: skip
    fig.text(
        0.01, 1 - 0.47 / height,
        "Stance of the latest text at each month end, in standard deviations from the bank's own "
        "average (above 0: more hawkish than usual for that bank)",
        fontsize=9, color=MUTED, va="top",
    )  # fmt: skip
    keys = [plt.Line2D([], [], color=BANK, linewidth=2), plt.Line2D([], [], color=OTHERS, lw=1.5)]
    fig.legend(
        keys, ["This bank", "Mean of the other banks"], loc="upper left", ncols=2,
        frameon=False, fontsize=9, labelcolor=INK, bbox_to_anchor=(0.003, 1 - 0.66 / height),
    )  # fmt: skip
    fig.tight_layout(rect=(0, 0, 1, 1 - 1.05 / height))
    return fig


def main(argv: list[str] | None = None) -> int:
    series = (argv or ["statement"])[0]
    if series not in panel.SERIES:
        raise SystemExit(f"unknown series {series!r}: one of {', '.join(panel.SERIES)}")
    fig = draw(pd.read_parquet(panel.PANEL), series)
    FIGURES.mkdir(parents=True, exist_ok=True)
    path = FIGURES / f"stance_panel_{series}.png"
    fig.savefig(path, dpi=150, facecolor="white")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
