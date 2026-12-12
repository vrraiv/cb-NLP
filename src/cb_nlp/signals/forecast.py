"""Probabilities of cut, hold and hike at meetings not yet decided, logged so they can be
scored once the decisions are known: a prospective test of the models of :mod:`.validate`.

    uv run python -m cb_nlp.signals.forecast predict ecb:2026-12-17 boe:2026-12-17 boj:2026-12-18
    uv run python -m cb_nlp.signals.forecast score

Run ``predict`` after refreshing the corpus, the decisions and the signals, so that the texts
and decisions released since the last run are in; it prints how current each input is. Each
upcoming meeting is ``bank:announcement date``; one per bank.

Models. The ordered logit of :mod:`.validate`,

    P(y <= k) = F(theta_k - b_cut * cut_{t-1} - b_hike * hike_{t-1} - x_t'g),

fitted on every decided meeting with all three models' inputs known (the same rows for each),
with ``x_t``:

- ``last_decision``: nothing (the baseline of the validation);
- ``primary``: the stance of the bank's latest statement, ``z_dec_stance`` (the primary test,
  fixed in advance; out of sample +0.029 a meeting over the baseline);
- ``post_hoc``: ``others_action`` (the mean of the other banks' latest decisions) and
  ``z_dec_stance``; the best of the specifications run, but chosen after seeing the results.

The inputs of an upcoming meeting are built exactly as for a past one: the statement counted is
the latest released before the announcement (normally the one of the bank's last meeting),
standardised on the bank's earlier statements; ``others_action`` takes the other banks'
decisions announced before it, never another upcoming meeting.

Log. ``predict`` appends one row per meeting and model to ``LOG`` (``data/forecasts/``, kept in
git: commit it before the announcements, so the record shows the forecast came first). The
inputs are logged with the probabilities. Rows from another source, such as market pricing, go
in the same file by hand: ``made_at``, ``bank``, ``announcement_date``, ``model`` (e.g.
``market``) and ``p_cut``, ``p_hold``, ``p_hike`` summing to 1. For a market, ``p_cut`` is the
probability of any cut, whatever its size.

Scoring. ``score`` keeps, for each meeting and model, the latest row made before the day of the
announcement (a forecast made on the day does not count), joins the decision from
``policy_decisions`` and reports ``log P(actual decision)``, per meeting and as a mean over the
meetings every model scored.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, date, datetime

import numpy as np
import pandas as pd

from cb_nlp.paths import DATA, PROCESSED
from cb_nlp.signals import meeting, ordered_logit, validate

LOG = DATA / "forecasts" / "forecasts.csv"
ACTIONS = list(validate.ACTIONS)  # cut, hold, hike
PROBS = [f"p_{a}" for a in ACTIONS]
MODELS = {
    "last_decision": [],
    "primary": validate.PRIMARY,
    "post_hoc": ["others_action", *validate.PRIMARY],
}
INPUTS = ["prev_action", "z_dec_stance", "dec_stance", "dec_release_date", "others_action"]
STALE_DAYS = 100  # longest normal gap between meetings (SNB, quarterly) plus a margin


def parse_meeting(text: str) -> tuple[str, date]:
    bank, _, day = text.partition(":")
    if not bank or not day:
        raise argparse.ArgumentTypeError(f"expected bank:YYYY-MM-DD, got {text!r}")
    return bank.strip().lower(), date.fromisoformat(day.strip())


def add_upcoming(
    meetings: pd.DataFrame, decisions: pd.DataFrame, upcoming: list[tuple[str, date]]
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, tuple[str, date]]]:
    """The meetings and decisions with the upcoming meetings added (with no decision), and the
    id each upcoming meeting has. A meeting already in ``meetings`` keeps its id; one already
    decided, or one before the bank's latest meeting, is refused."""
    banks = [b for b, _ in upcoming]
    if len(set(banks)) < len(banks):
        raise ValueError("one upcoming meeting per bank")
    known = set(meetings["bank"])
    days = pd.to_datetime(meetings["announcement_date"])
    decided = set(decisions.loc[decisions["action"].notna(), "meeting_id"])
    new_meetings, new_decisions, ids = [], [], {}
    for bank, day in upcoming:
        if bank not in known:
            raise ValueError(f"unknown bank {bank!r}; banks: {sorted(known)}")
        mine = meetings[(meetings["bank"] == bank)]
        same = mine[days[mine.index] == pd.Timestamp(day)]
        if len(same):
            mid = same["meeting_id"].iloc[0]
            if mid in decided:
                raise ValueError(f"{mid} is already decided: use `score`")
        else:
            later = mine[days[mine.index] > pd.Timestamp(day)]
            if len(later):
                raise ValueError(f"{bank} has meetings after {day}: {later['meeting_id'].tolist()}")
            mid = f"{bank}_{day:%Y%m%d}"
            new_meetings.append(
                {"meeting_id": mid, "bank": bank, "announcement_date": day, "unscheduled": False}
            )
        if mid not in set(decisions["meeting_id"]):
            new_decisions.append({"meeting_id": mid, "bank": bank, "action": None})
        ids[mid] = (bank, day)
    meetings = pd.concat([meetings, pd.DataFrame(new_meetings)], ignore_index=True)
    decisions = pd.concat([decisions, pd.DataFrame(new_decisions)], ignore_index=True)
    return meetings, decisions, ids


def predict(
    signals: pd.DataFrame,
    decisions: pd.DataFrame,
    meetings: pd.DataFrame,
    upcoming: list[tuple[str, date]],
) -> pd.DataFrame:
    """One row per upcoming meeting and model (:data:`MODELS`): the probabilities, the inputs
    and the number of meetings each model was fitted on."""
    meetings, decisions, ids = add_upcoming(meetings, decisions, upcoming)
    signals = signals.assign(counts_toward=meeting.counts_toward(signals, meetings))
    rows = validate.frame(signals, decisions, meetings, frozenset(ids))
    pending = rows[rows["pending"]].set_index("meeting_id")
    missing = sorted(set(ids) - set(pending.index))
    if missing:
        raise ValueError(
            f"no previous decision known for {missing}: the bank's last meeting has no decision "
            "in policy_decisions (refresh it)"
        )
    known = rows[~rows["pending"]]
    used = sorted({c for spec in MODELS.values() for c in spec})
    train = known.dropna(subset=used)
    out = []
    for name, extra in MODELS.items():
        features = [*validate.BASE, *extra]
        model = ordered_logit.fit(train[features].to_numpy(), train["y"].to_numpy())
        x = pending.loc[list(ids), features]
        probs = np.full((len(x), len(ACTIONS)), np.nan)
        ok = x.notna().all(axis=1).to_numpy()
        if ok.any():
            probs[ok] = ordered_logit.predict(model, x[ok].to_numpy())
        part = pd.DataFrame(probs, columns=PROBS, index=x.index)
        part["model"] = name
        part["n_train"] = len(train)
        part["converged"] = model.converged
        out.append(part)
    table = pd.concat(out).join(pending[["bank", "announcement_date", *INPUTS]])
    table = table.reset_index().rename(columns={"index": "meeting_id"})
    table["announcement_date"] = table["announcement_date"].dt.date
    return table[["bank", "meeting_id", "announcement_date", "model", *PROBS, *INPUTS,
                  "n_train", "converged"]]  # fmt: skip


def currency(
    signals: pd.DataFrame, decisions: pd.DataFrame, meetings: pd.DataFrame, table: pd.DataFrame
) -> list[str]:
    """Warnings about inputs that look out of date for the upcoming meetings."""
    out = []
    dated = decisions[["meeting_id", "bank", "action"]].merge(
        meetings[["meeting_id", "announcement_date"]], on="meeting_id"
    )  # policy_decisions carries its own announcement_date: keep one
    dated = dated[dated["action"].notna()]
    dated["announcement_date"] = pd.to_datetime(dated["announcement_date"])
    for _, r in table.drop_duplicates("meeting_id").iterrows():
        day = pd.Timestamp(r["announcement_date"])
        last = dated.loc[dated["bank"] == r["bank"], "announcement_date"].max()
        if (day - last).days > STALE_DAYS:
            out.append(f"{r['meeting_id']}: the bank's last known decision is of {last:%Y-%m-%d}")
        released = r["dec_release_date"]
        if pd.isna(released):
            out.append(f"{r['meeting_id']}: no statement counts toward it")
        elif pd.Timestamp(released) < last:
            out.append(f"{r['meeting_id']}: the statement used ({released:%Y-%m-%d}) is older "
                       f"than the bank's last decision ({last:%Y-%m-%d})")  # fmt: skip
    return out


def log(table: pd.DataFrame, corpus_through, decisions_through, path=None) -> None:
    path = LOG if path is None else path
    rows = table.assign(
        made_at=datetime.now(UTC).isoformat(timespec="seconds"),
        corpus_through=corpus_through,
        decisions_through=decisions_through,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        rows = pd.concat([pd.read_csv(path), rows], ignore_index=True)
    first = ["made_at", "bank", "meeting_id", "announcement_date", "model", *PROBS]
    rows[first + [c for c in rows if c not in first]].to_csv(path, index=False)


def score(forecasts: pd.DataFrame, decisions: pd.DataFrame, meetings: pd.DataFrame):
    """Per meeting and model, ``log P(actual decision)`` of the latest forecast made before the
    day of the announcement; meetings not yet decided are left out."""
    f = forecasts.dropna(subset=PROBS, how="all").copy()  # a model whose inputs were missing
    total = f[PROBS].sum(axis=1)
    if ((total - 1).abs() > 0.01).any():
        bad = f.loc[(total - 1).abs() > 0.01, ["bank", "announcement_date", "model"]]
        raise ValueError(f"probabilities do not sum to 1:\n{bad.to_string()}")
    f["made_day"] = pd.to_datetime(f["made_at"], utc=True).dt.tz_localize(None).dt.normalize()
    f["announcement_date"] = pd.to_datetime(f["announcement_date"])
    f = f[f["made_day"] < f["announcement_date"]]
    f = f.sort_values("made_at").drop_duplicates(
        ["bank", "announcement_date", "model"], keep="last"
    )
    actual = decisions[["meeting_id", "action"]].merge(
        meetings[["meeting_id", "bank", "announcement_date"]], on="meeting_id"
    )
    actual["announcement_date"] = pd.to_datetime(actual["announcement_date"])
    f = f.drop(columns=["meeting_id"], errors="ignore").merge(
        actual[actual["action"].notna()], on=["bank", "announcement_date"]
    )
    f["p_actual"] = [r[f"p_{r['action']}"] for _, r in f.iterrows()]
    f["logp"] = np.log(f["p_actual"])
    return f[["bank", "meeting_id", "announcement_date", "model", "action", *PROBS,
              "p_actual", "logp"]]  # fmt: skip


def _load():
    return (
        pd.read_parquet(meeting.SIGNALS),
        pd.read_parquet(PROCESSED / "policy_decisions.parquet"),
        pd.read_parquet(PROCESSED / "meetings.parquet"),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("predict", help="probabilities for upcoming meetings")
    p.add_argument("meetings", nargs="+", type=parse_meeting, metavar="bank:YYYY-MM-DD")
    p.add_argument("--no-log", action="store_true", help=f"print only; do not append to {LOG}")
    sub.add_parser("score", help=f"score the forecasts in {LOG} against the decisions")
    args = parser.parse_args(argv)
    signals, decisions, meetings = _load()

    if args.command == "score":
        scored = score(pd.read_csv(LOG), decisions, meetings)
        if scored.empty:
            print("no logged forecast has a decision yet")
            return 0
        print(scored.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
        wide = scored.pivot_table(index="meeting_id", columns="model", values="logp")
        common = wide.dropna()
        print(f"\nmean log score on the {len(common)} meetings every model scored "
              "(higher is better; 1/3 each scores -1.099):")  # fmt: skip
        print(common.mean().sort_values(ascending=False).round(3).to_string())
        return 0

    table = predict(signals, decisions, meetings, args.meetings)
    corpus = pd.to_datetime(signals["release_date"]).max().date()
    dated = decisions[decisions["action"].notna()][["meeting_id"]].merge(
        meetings[["meeting_id", "announcement_date"]], on="meeting_id"
    )
    through = pd.to_datetime(dated["announcement_date"]).max().date()
    print(f"texts released through {corpus}; decisions known through {through}; "
          f"fitted on {table['n_train'].iloc[0]} meetings\n")  # fmt: skip
    order = {m: k for k, m in enumerate(dict.fromkeys(table["meeting_id"]))}
    show = table.sort_values("meeting_id", key=lambda c: c.map(order), kind="stable")
    print(
        show.set_index(["meeting_id", "model"])[PROBS].to_string(float_format=lambda v: f"{v:.2f}")
    )
    inputs = table.drop_duplicates("meeting_id").set_index("meeting_id")[INPUTS]
    print("\ninputs:\n" + inputs.to_string(float_format=lambda v: f"{v:+.2f}"))
    for warning in currency(signals, decisions, meetings, table):
        print(f"warning: {warning}", file=sys.stderr)
    if not table["converged"].all():
        print("warning: a fit did not converge", file=sys.stderr)
    if not args.no_log:
        log(table, corpus, through)
        print(f"\nappended {len(table)} rows to {LOG}; commit it before the announcements")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
