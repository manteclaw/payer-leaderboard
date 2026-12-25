#!/usr/bin/env python3
"""Honest payer leaderboard for a pay-per-call API.

Reads a settlement ledger (JSON Lines) plus an evidence-based
payer-labels file, aggregates settlements per payer, and renders
a leaderboard locally as Markdown or JSON. Nothing is published
and no network call is made: output goes to stdout or a file you
name.

Why labels matter: a machine-paced repeat payer (a listing-venue
health check or catalog prober) can easily be your most frequent
"customer" by settlement count. Presenting that as demand would
be dishonest. So:

- ``prober`` payers are excluded from the ranking and reported
  separately, labelled as excluded. Probing is not demand.
- ``self`` payers (your own wallet paying your own API, e.g. for
  end-to-end tests) are excluded from the ranking AND from all
  totals, and reported separately.
- ``incentivized`` payers (paid via a task/bounty programme;
  ``task-incentivized`` is accepted as an alias) stay in the
  ranking but are labelled, counted separately in the totals,
  and never counted as identified buyers. Incentivized volume
  is not organic demand either.
- ``buyer`` means an identified genuine buyer. ``crawler`` and
  ``directory`` labels are carried through as-is. Anything with
  no label is ``unknown`` -- never silently upgraded to buyer.

USD: USD-denominated currencies (USDC, RLUSD, USDM, USDCx) are
taken at face value; ledger ``value`` is in atomic units with
6 decimals, so 10000 means 0.01. Non-USD settlements are counted
in settlements, and their USD figure comes from the labels
file's ``total_usd`` for that payer when present (converted by
whoever produced the labels, at their rates); without it, only
the USD-denominated part is counted.

Endpoints: a settlement carries an endpoint name ONLY where the
labels file proves it (an ``endpoint_attribution`` entry matched
by transaction id, e.g. from a receipt). Chain/ledger data
records amount, payer, and time -- not which endpoint was
called -- so an endpoint is never guessed from the amount or
price tier. The totals state how many settlements are
attributed and how many are not provable.

Ranking: settlement count descending, then USD descending.
Payer identifiers longer than 11 characters are truncated in
the output so a public leaderboard does not republish full
addresses.
"""
import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

USD_CURRENCIES = ("USDC", "RLUSD", "USDM", "USDCx")

# Label spellings accepted in the labels file, normalised to the
# public spelling used in the output.
LABEL_ALIASES = {
    "task-incentivized": "incentivized",
    "own-wallet": "self",
    "self-payment": "self",
}

PROBER_NOTE = (
    "Machine-paced repeat payer; pattern fits a listing-venue "
    "health-check/catalog prober. Excluded from the ranking: "
    "not demand."
)
SELF_NOTE = (
    "Own-wallet / self-payment (e.g. end-to-end tests). "
    "Excluded from the ranking and from all totals: not demand."
)


def trunc(addr):
    """Truncate a payer identifier for public display."""
    return addr[:10] + "…" if len(addr) > 11 else addr


def normalise_label(label):
    label = (label or "unknown").strip().lower()
    return LABEL_ALIASES.get(label, label)


def load_labels(path):
    """Load the payer-labels file.

    Accepts either a JSON list of records or a JSON object whose
    values are records. Each record:

        {"rail": "base", "address": "payer_alpha",
         "label": "buyer",
         "total_usd": 1.23,                # optional
         "endpoints": {"name": 3},         # optional, proven only
         "endpoint_coverage": "3 of 5",    # optional, free text
         "endpoint_attribution": [         # optional, proven only
             {"tx": "tx-1", "endpoint": "name"}]}

    ``payer`` is accepted as an alias for ``address`` and ``rail``
    defaults to "default".
    """
    labels, record_usd = {}, {}
    record_endpoints, record_coverage = {}, {}
    tx_endpoint = {}
    if not path:
        return (labels, record_usd, record_endpoints,
                record_coverage, tx_endpoint)
    data = json.loads(Path(path).read_text())
    records = data.values() if isinstance(data, dict) else data
    for v in records:
        rail = v.get("rail") or "default"
        addr = v.get("address") or v.get("payer")
        if not addr:
            continue
        key = (rail, addr)
        labels[key] = normalise_label(v.get("label"))
        record_usd[key] = float(v.get("total_usd") or 0)
        if v.get("endpoints"):
            record_endpoints[key] = v["endpoints"]
        if v.get("endpoint_coverage"):
            record_coverage[key] = v["endpoint_coverage"]
        for a in v.get("endpoint_attribution") or []:
            if a.get("tx") and a.get("endpoint"):
                tx_endpoint[a["tx"]] = a["endpoint"]
    return (labels, record_usd, record_endpoints,
            record_coverage, tx_endpoint)


def iter_ledger_rows(paths):
    """Yield ledger rows from one or more JSONL files.

    Each line is one settlement:

        {"rail": "base", "from": "payer_alpha", "value": 10000,
         "currency": "USDC", "ts": "2026-01-01T00:00:00Z",
         "tx": "tx-alpha-1"}

    ``from`` and ``value`` (atomic units, 6 decimals for USD
    currencies) are required; ``rail`` defaults to "default",
    ``currency`` to "USDC", ``ts``/``tx`` to "".
    """
    for path in paths:
        for lineno, line in enumerate(
                Path(path).read_text().splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"{path}:{lineno}: invalid JSON: {exc}"
                ) from exc
            if "from" not in row or "value" not in row:
                raise ValueError(
                    f"{path}:{lineno}: row needs 'from' and "
                    f"'value' fields")
            yield row


def build(ledger_paths, labels_path=None, explorer_template=None):
    """Aggregate ledgers + labels into a leaderboard snapshot.

    ``explorer_template`` is an optional URL template containing
    ``{tx}`` used to build a per-settlement explorer link; by
    default no link is emitted (``tx_url`` is null).
    """
    (labels, record_usd, record_endpoints,
     record_coverage, tx_endpoint) = load_labels(labels_path)

    groups = defaultdict(lambda: {"n": 0, "usd_face": 0.0,
                                  "non_usd": 0, "first": None,
                                  "last": None})
    settlements = []
    for r in iter_ledger_rows(ledger_paths):
        rail = r.get("rail") or "default"
        payer = r["from"]
        label = labels.get((rail, payer), "unknown")
        g = groups[(rail, payer)]
        g["n"] += 1
        cur = r.get("currency") or "USDC"
        if cur in USD_CURRENCIES:
            g["usd_face"] += r["value"] / 1e6
        else:
            g["non_usd"] += 1
        ts = r.get("ts") or ""
        if ts:
            g["first"] = min(g["first"] or ts, ts)
            g["last"] = max(g["last"] or ts, ts)
        if label == "self":
            # Counted in the excluded-self aggregate below, but
            # never in totals or the settlement list.
            continue
        tx = r.get("tx") or ""
        settlements.append({
            "ts": ts, "rail": rail, "label": label,
            "payer_truncated": trunc(payer),
            "amount_atomic": r["value"], "currency": cur,
            "amount_usd": (round(r["value"] / 1e6, 6)
                           if cur in USD_CURRENCIES else None),
            "tx": tx,
            "tx_url": (explorer_template.format(tx=tx)
                       if tx and explorer_template else None),
            # Endpoint only where a receipt proves it; never
            # inferred from amount/price tier.
            "endpoint": tx_endpoint.get(tx),
            "endpoint_status": (
                "proven by receipt"
                if tx in tx_endpoint else
                "not provable — ledger data records amount/"
                "payer/time, not the endpoint called"),
        })
    settlements.sort(key=lambda s: s["ts"], reverse=True)

    rows = []
    excluded = {"prober": None, "self": None}
    totals = {"settlements": 0, "usd": 0.0}
    label_counts = defaultdict(int)
    for (rail, addr), g in groups.items():
        label = labels.get((rail, addr), "unknown")
        usd = g["usd_face"]
        if g["non_usd"]:
            # Converted value only from the labels record.
            usd = record_usd.get((rail, addr), usd)
        usd = round(usd, 2)
        entry = {
            "payer_truncated": trunc(addr), "rail": rail,
            "label": label, "settlements": g["n"], "usd": usd,
            "first_seen": g["first"], "last_seen": g["last"],
            "endpoints_proven": record_endpoints.get(
                (rail, addr), {}),
            "endpoint_coverage": record_coverage.get(
                (rail, addr),
                "not checked / no receipt — endpoint not "
                "provable from ledger data"),
        }
        if label in excluded:
            agg = excluded[label]
            if agg is None:
                agg = dict(entry)
                agg["payers"] = 1
                excluded[label] = agg
            else:  # aggregate multiple probers / self wallets
                agg["settlements"] += g["n"]
                agg["usd"] = round(agg["usd"] + usd, 2)
                agg["payers"] += 1
                agg["payer_truncated"] = (
                    f"{agg['payers']} payers")
                agg["rail"] = "multiple"
            if label == "prober":
                # Prober volume is real settled volume, so it
                # stays in the headline totals; it is only kept
                # out of the ranking. Self volume is excluded
                # from totals entirely.
                totals["settlements"] += g["n"]
                totals["usd"] = round(totals["usd"] + usd, 2)
                label_counts[label] += g["n"]
            continue
        totals["settlements"] += g["n"]
        totals["usd"] = round(totals["usd"] + usd, 2)
        label_counts[label] += g["n"]
        rows.append(entry)

    rows.sort(key=lambda r: (-r["settlements"], -r["usd"],
                             r["last_seen"] or ""))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    for label, note in (("prober", PROBER_NOTE),
                        ("self", SELF_NOTE)):
        if excluded[label] is None:
            excluded[label] = {
                "payer_truncated": "—", "rail": "—",
                "label": label, "settlements": 0, "usd": 0.0,
                "payers": 0}
        excluded[label]["note"] = note

    totals.update({
        "ranked_settlements": sum(r["settlements"]
                                  for r in rows),
        "ranked_usd": round(sum(r["usd"] for r in rows), 2),
        "ranked_payers": len(rows),
        "prober_settlements": excluded["prober"]["settlements"],
        "prober_usd": excluded["prober"]["usd"],
        "self_excluded_settlements":
            excluded["self"]["settlements"],
        "self_excluded_usd": excluded["self"]["usd"],
        "unknown_settlements": label_counts.get("unknown", 0),
        "identified_buyers": sum(
            1 for (rail, addr) in groups
            if labels.get((rail, addr)) == "buyer"),
        "incentivized_settlements":
            label_counts.get("incentivized", 0),
        "endpoint_attributed_settlements": sum(
            1 for s in settlements if s["endpoint"]),
        "endpoint_not_provable_settlements": sum(
            1 for s in settlements if not s["endpoint"]),
    })
    # Reconciliation: the per-settlement rows must sum to the
    # same totals the leaderboard publishes, and ranked + prober
    # must equal the headline total (self is outside both). USD
    # rows sum at face; a non-USD row carries amount_usd=null
    # (its converted value lives only in the group total), so
    # the USD check is exact only when there are no non-USD
    # rows -- the count check is always exact.
    assert len(settlements) == totals["settlements"], (
        len(settlements), totals["settlements"])
    assert (totals["ranked_settlements"]
            + totals["prober_settlements"]
            == totals["settlements"])
    usd_rows = [s for s in settlements
                if s["amount_usd"] is not None]
    if len(usd_rows) == len(settlements):
        assert round(sum(s["amount_usd"] for s in usd_rows),
                     2) == totals["usd"], (
            sum(s["amount_usd"] for s in usd_rows),
            totals["usd"])
    return {
        "generated_at": datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        "source": "ledger file(s) + payer labels "
                  "(self-payments excluded from totals); "
                  "endpoint proven by receipt for "
                  f"{totals['endpoint_attributed_settlements']}/"
                  f"{totals['settlements']} settlements — for "
                  "the rest the endpoint is not provable from "
                  "ledger data (amount/payer/time only) and is "
                  "never guessed from the price tier",
        "totals": totals, "rows": rows, "excluded": excluded,
        "settlements": settlements,
    }


def _cell(value):
    return str(value).replace("|", "\\|")


def render_markdown(snap):
    """Render a snapshot as a Markdown leaderboard."""
    t = snap["totals"]
    lines = [
        "# Payer leaderboard",
        "",
        f"Generated {snap['generated_at']} · "
        f"{t['settlements']} settlements · ${t['usd']:.2f} "
        f"total (self-payments excluded)",
        "",
        "| Rank | Payer | Rail | Label | Settlements | USD | "
        "First seen | Last seen |",
        "|---:|---|---|---|---:|---:|---|---|",
    ]
    for r in snap["rows"]:
        lines.append(
            f"| {r['rank']} | {_cell(r['payer_truncated'])} "
            f"| {_cell(r['rail'])} | {_cell(r['label'])} "
            f"| {r['settlements']} | ${r['usd']:.2f} "
            f"| {r['first_seen'] or '—'} "
            f"| {r['last_seen'] or '—'} |")
    lines += [
        "",
        f"Ranked: {t['ranked_settlements']} settlements · "
        f"${t['ranked_usd']:.2f} · {t['ranked_payers']} payers · "
        f"{t['identified_buyers']} identified buyers · "
        f"{t['incentivized_settlements']} incentivized "
        f"settlements (labelled above, not organic demand) · "
        f"{t['unknown_settlements']} unknown settlements",
        "",
        "## Excluded from the ranking",
        "",
    ]
    for label in ("prober", "self"):
        e = snap["excluded"][label]
        lines.append(
            f"- **{label}** — {_cell(e['payer_truncated'])} "
            f"({_cell(e['rail'])}): {e['settlements']} "
            f"settlements · ${e['usd']:.2f}. {e['note']}")
    lines += [
        "",
        f"Endpoint attribution: proven by receipt for "
        f"{t['endpoint_attributed_settlements']}/"
        f"{t['settlements']} settlements; for the rest the "
        f"endpoint is not provable from ledger data "
        f"(amount/payer/time only) and is never guessed from "
        f"the price tier.",
        "",
    ]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Build an honest payer leaderboard from a "
                    "settlement ledger + payer labels. Local "
                    "output only; nothing is published.")
    parser.add_argument(
        "--ledger", action="append", required=True,
        metavar="FILE",
        help="settlement ledger JSONL file (repeatable, one "
             "per rail if you keep them separate)")
    parser.add_argument(
        "--labels", metavar="FILE",
        help="payer labels JSON file (optional; unlabelled "
             "payers are reported as unknown)")
    parser.add_argument(
        "--format", choices=("markdown", "json"),
        default="markdown", help="output format "
        "(default: markdown)")
    parser.add_argument(
        "--output", metavar="FILE",
        help="write output to this file instead of stdout")
    parser.add_argument(
        "--explorer-template", metavar="URL",
        help="optional explorer URL template containing {tx}, "
             "used for per-settlement tx_url in JSON output")
    args = parser.parse_args(argv)
    if (args.explorer_template
            and "{tx}" not in args.explorer_template):
        parser.error("--explorer-template must contain {tx}")
    snap = build(args.ledger, args.labels,
                 args.explorer_template)
    if args.format == "json":
        out = json.dumps(snap, indent=2) + "\n"
    else:
        out = render_markdown(snap)
    if args.output:
        Path(args.output).write_text(out)
    else:
        sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
