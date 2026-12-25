# payer-leaderboard

An honest payer leaderboard for a pay-per-call API: rank your real
payers while labelling — and where appropriate excluding — probers,
self-payments, and incentivized payments. **Probing is not demand**,
and this tool exists so your leaderboard never presents it as demand.

Single-file Python 3 CLI, standard library only. It reads local files
and writes local output (stdout or a file you name). It makes no
network calls and publishes nothing; what you do with the rendered
leaderboard is up to you.

## Why

If you sell API calls for fractions of a cent, your most frequent
"customer" by settlement count may not be a customer at all:

- A **prober** — a listing-venue health check or catalog crawler
  paying the minimum on a machine-paced schedule — can out-settle
  every genuine buyer. Ranking it #1 would be presenting probing as
  demand.
- **Self-payments** (your own wallet paying your own API for
  end-to-end tests) are not revenue.
- **Incentivized** payments (a task/bounty programme paying people
  to try your API) are real settlements but not organic demand, and
  must never be counted as identified buyers.
- **Unknown** payers are unknown. They are labelled as such, never
  silently upgraded to "buyer".

## Install

No dependencies. Python 3.9+ and this repo:

```bash
git clone https://github.com/manteclaw/payer-leaderboard.git
cd payer-leaderboard
python3 payer_leaderboard.py --help
```

Or copy `payer_leaderboard.py` anywhere and run it directly.

## Usage

```bash
# Markdown leaderboard to stdout (default format)
python3 payer_leaderboard.py \
  --ledger examples/sample-ledger.jsonl \
  --labels examples/sample-labels.json

# Full JSON snapshot (totals, ranked rows, excluded aggregates,
# and every individual settlement) to a file
python3 payer_leaderboard.py \
  --ledger ledger-base.jsonl \
  --ledger ledger-solana.jsonl \
  --labels labels.json \
  --format json \
  --output leaderboard.json
```

Options:

- `--ledger FILE` — settlement ledger, JSON Lines. Required;
  repeatable (e.g. one file per payment rail).
- `--labels FILE` — payer labels, JSON. Optional; without it every
  payer is reported as `unknown`.
- `--format markdown|json` — default `markdown`.
- `--output FILE` — write to a file instead of stdout.
- `--explorer-template URL` — optional URL template containing
  `{tx}`, used to build a per-settlement `tx_url` in JSON output.
  By default `tx_url` is `null`; no explorer is assumed.

## Inputs

### Ledger (JSONL)

One JSON object per line, one settlement per line:

```json
{"rail": "base", "from": "payer_alpha", "value": 50000, "currency": "USDC", "ts": "2026-01-02T00:00:00Z", "tx": "tx-alpha-1"}
```

| Field | Required | Meaning |
|---|---|---|
| `from` | yes | Payer identifier (address or any stable id). Truncated in output if longer than 11 characters. |
| `value` | yes | Amount in atomic units. USD-denominated currencies use 6 decimals, so `10000` = 0.01. |
| `rail` | no | Payment rail/network name, e.g. `base`, `solana`. Defaults to `default`. Labels are matched per `(rail, payer)`. |
| `currency` | no | Defaults to `USDC`. |
| `ts` | no | ISO-8601 timestamp string; used for first/last seen and settlement ordering. |
| `tx` | no | Transaction id; used for endpoint attribution matching and the optional explorer link. |

### Labels (JSON)

A list of records, or an object whose values are records:

```json
[
  {"rail": "base", "address": "prober_bot", "label": "prober"},
  {"rail": "base", "address": "payer_alpha", "label": "buyer",
   "endpoint_attribution": [{"tx": "tx-alpha-1", "endpoint": "example-endpoint"}]}
]
```

| Field | Required | Meaning |
|---|---|---|
| `address` | yes | Payer identifier, matching the ledger's `from`. `payer` is accepted as an alias. |
| `label` | yes | One of the labels below. |
| `rail` | no | Defaults to `default`. |
| `total_usd` | no | Converted USD total for this payer. Used when the payer has non-USD settlements (see below). |
| `endpoints` | no | Proven endpoint counts, carried into the JSON row as `endpoints_proven`. |
| `endpoint_coverage` | no | Free-text coverage note, carried into the JSON row. |
| `endpoint_attribution` | no | List of `{"tx": ..., "endpoint": ...}` — the only way a settlement gets an endpoint name (see below). |

## Labelling rules

| Label | In ranking? | In headline totals? | Notes |
|---|---|---|---|
| `buyer` | yes | yes | Identified genuine buyer; counted in `identified_buyers`. |
| `unknown` (or no label) | yes | yes | Never upgraded to buyer. |
| `crawler`, `directory` | yes | yes | Carried through as labelled. |
| `incentivized` (alias `task-incentivized`) | yes, labelled | yes | Counted separately as `incentivized_settlements`; never an identified buyer; not organic demand. |
| `prober` | **no** | yes | Real settled volume, so it stays in headline totals, but it is reported in a separate "excluded" section — never ranked, never presented as demand. Multiple probers are aggregated. |
| `self` (aliases `own-wallet`, `self-payment`) | **no** | **no** | Own-wallet/test payments. Excluded from ranking, totals, and the per-settlement list; reported only in the excluded section. |

Labels are evidence you supply — the tool does not guess who is a
prober. If your most frequent payer is machine-paced and you have
evidence it is a venue health check, label it `prober`; until then
it honestly reads `unknown`.

## Ranking and totals

- Ranking is by **settlement count descending, then USD
  descending**.
- USD-denominated currencies (`USDC`, `RLUSD`, `USDM`, `USDCx`) are
  taken at face value from the atomic `value`.
- Non-USD settlements are counted in settlement counts. Their USD
  figure comes from the labels file's `total_usd` for that payer
  when present (converted by whoever produced the labels, at their
  rates); without it, only the USD-denominated part counts. In JSON,
  a non-USD settlement carries `amount_usd: null`.
- Totals always reconcile: ranked settlements + prober settlements
  = headline settlements, and the per-settlement rows sum to the
  headline count (and to headline USD when all settlements are
  USD-denominated). The tool asserts this before rendering.
- **Endpoints are proven, never guessed.** A settlement carries an
  endpoint name only where `endpoint_attribution` matches its `tx`
  (e.g. from a signed receipt). Ledger/chain data records amount,
  payer, and time — not which endpoint was called — so no endpoint
  is ever inferred from the amount or price tier. The totals state
  how many settlements are attributed and how many are not provable.

## Example

`examples/` contains fully synthetic sample data — fake payer ids,
invented amounts: a prober with more settlements than anyone, a
self-wallet, an incentivized payer, two identified buyers, and one
unknown payer. Running:

```bash
python3 payer_leaderboard.py \
  --ledger examples/sample-ledger.jsonl \
  --labels examples/sample-labels.json
```

produces (the `Generated` timestamp will differ):

```markdown
# Payer leaderboard

Generated 2026-12-25T15:07:30Z · 26 settlements · $0.67 total (self-payments excluded)

| Rank | Payer | Rail | Label | Settlements | USD | First seen | Last seen |
|---:|---|---|---|---:|---:|---|---|
| 1 | payer_alpha | base | buyer | 5 | $0.25 | 2026-01-02T00:00:00Z | 2026-01-06T00:00:00Z |
| 2 | task_runner | base | incentivized | 4 | $0.04 | 2026-01-03T00:00:00Z | 2026-01-06T00:00:00Z |
| 3 | payer_beta | solana | unknown | 3 | $0.06 | 2026-01-04T00:00:00Z | 2026-01-06T00:00:00Z |
| 4 | payer_gamma | base | buyer | 2 | $0.20 | 2026-01-05T00:00:00Z | 2026-01-06T00:00:00Z |

Ranked: 14 settlements · $0.55 · 4 payers · 2 identified buyers · 4 incentivized settlements (labelled above, not organic demand) · 3 unknown settlements

## Excluded from the ranking

- **prober** — prober_bot (base): 12 settlements · $0.12. Machine-paced repeat payer; pattern fits a listing-venue health-check/catalog prober. Excluded from the ranking: not demand.
- **self** — self_wallet (base): 7 settlements · $0.07. Own-wallet / self-payment (e.g. end-to-end tests). Excluded from the ranking and from all totals: not demand.

Endpoint attribution: proven by receipt for 1/26 settlements; for the rest the endpoint is not provable from ledger data (amount/payer/time only) and is never guessed from the price tier.
```

Note what the sample demonstrates: `prober_bot` settled 12 times —
more than any ranked payer — yet appears only in the excluded
section; `self_wallet`'s 7 settlements are outside every total
(33 ledger rows − 7 self = 26); `task_runner` is ranked but
labelled `incentivized`; `payer_gamma` paid more USD than
`payer_beta` but ranks below it, because ranking is by settlement
count first.

With `--format json` you additionally get the `totals` object,
per-payer rows (including `endpoints_proven` and
`endpoint_coverage`), the excluded aggregates, and every
individual settlement with its label, truncated payer, amount,
currency, `tx`, optional `tx_url`, and endpoint status.

## Tests

Offline, standard library only:

```bash
python3 -m unittest discover -s tests -v
```

13 tests cover prober/self exclusion, incentivized labelling,
ranking order and tie-breaking, totals reconciliation, endpoint
proof (and non-guessing), non-USD handling, label aliases,
truncation, and the CLI.

## License

MIT — see [LICENSE](LICENSE).
