"""Generate a seeded, reproducible synthetic bank statement and general ledger.

The generator starts from a set of ledger (book) transactions and derives the
bank statement from them, deliberately injecting the messiness a real monthly
reconciliation has to cope with:

* exact          - bank line mirrors the ledger (reference formatting may differ)
* posting_lag    - bank clears 4-6 days after the book date
* ref_typo       - bank reference has a transposed / replaced / dropped character
* ref_missing    - bank line has no reference, only the payer/payee name
* amount_variance- bank amount differs slightly (bank charges, FX rounding)
* in_transit     - in the ledger but not yet on the statement (ledger-only)
* bank_only      - charges, interest, unidentified items (bank-only)
* duplicate_bank - the bank feed contains the same line twice

A ground-truth file records which bank line belongs to which ledger line. The
matcher never reads it; it is only used to measure matching accuracy.
All company names are fictional.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .config import Config, DEFAULT

CUSTOMERS = [
    "Northwind Traders Ltd", "Contoso Retail Group", "Fabrikam Industries Inc",
    "Adventure Works Cycles", "Tailspin Toys Ltd", "Wide World Importers",
    "Litware Solutions Plc", "Proseware Analytics", "Woodgrove Hospitality",
    "Blue Yonder Airlines", "Coho Winery", "Alpine Ski House",
]
VENDORS = [
    "Lucerne Publishing", "Margie's Travel", "Trey Research Llc",
    "Graphic Design Institute", "Humongous Insurance Co", "City Power And Light",
    "Southridge Video", "Consolidated Messenger", "Fourth Coffee Supplies",
    "Datum Corporation",
]

SCENARIOS = ["exact", "posting_lag", "ref_typo", "ref_missing", "amount_variance", "in_transit"]
SCENARIO_P = [0.78, 0.05, 0.05, 0.03, 0.03, 0.06]
N_DUPLICATES = 4
N_BANK_ONLY = 12


def _bank_name(name: str) -> str:
    """Banks usually show an upper-case, truncated payer/payee name."""
    return name.upper().replace("'", "")[:18].strip()


def _format_ref(ref: str, rng: np.random.Generator) -> str:
    """Same reference, different formatting (normalises to the same value)."""
    style = rng.integers(0, 3)
    if style == 0:
        return ref
    if style == 1:
        return ref.replace("-", "")
    return ref.replace("-", " ")


def _typo_ref(ref: str, rng: np.random.Generator) -> str:
    """Introduce one realistic keying error into the numeric part of a reference."""
    prefix, digits = ref.split("-")
    d = list(digits)
    kind = rng.integers(0, 3)
    if kind == 0:  # transpose two adjacent digits (make sure they differ)
        for _ in range(10):
            i = int(rng.integers(0, len(d) - 1))
            if d[i] != d[i + 1]:
                d[i], d[i + 1] = d[i + 1], d[i]
                break
        else:
            d[-1] = str((int(d[-1]) + 1) % 10)
    elif kind == 1:  # replace one digit
        i = int(rng.integers(0, len(d)))
        d[i] = str((int(d[i]) + int(rng.integers(1, 9))) % 10)
    else:  # drop the last digit (truncated field)
        d = d[:-1]
    return f"{prefix}{''.join(d)}"


def generate(cfg: Config = DEFAULT) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Return (ledger, bank, ground_truth) DataFrames."""
    rng = np.random.default_rng(cfg.seed)
    start = pd.Timestamp(f"{cfg.period}-01")
    end = start + pd.offsets.MonthEnd(0)
    bdays = pd.bdate_range(start, end)

    ref_numbers = rng.choice(np.arange(10_000, 99_999), size=cfg.n_ledger, replace=False)

    ledger_rows, bank_rows, truth_rows = [], [], []
    for i in range(cfg.n_ledger):
        is_receipt = rng.random() < 0.55
        party = str(rng.choice(CUSTOMERS if is_receipt else VENDORS))
        ref = f"{'INV' if is_receipt else 'PO'}-{ref_numbers[i]}"
        amount = float(np.clip(round(rng.lognormal(mean=7.0, sigma=1.15), 2), 25, 75_000))
        amount = amount if is_receipt else -amount
        book_date = bdays[int(rng.integers(0, len(bdays)))]
        ledger_id = f"GL-{i + 1:05d}"
        ledger_rows.append({
            "ledger_id": ledger_id,
            "posting_date": book_date,
            "amount": round(amount, 2),
            "reference": ref,
            "counterparty": party,
            "gl_account": "1100 Accounts Receivable" if is_receipt else "2000 Accounts Payable",
            "description": f"{'Customer receipt' if is_receipt else 'Supplier payment'} {ref}",
        })

        scenario = str(rng.choice(SCENARIOS, p=SCENARIO_P))
        if scenario == "in_transit":
            truth_rows.append({"bank_key": None, "ledger_id": ledger_id, "scenario": scenario})
            continue

        lag = int(rng.choice([4, 5, 6])) if scenario == "posting_lag" else int(rng.choice([0, 0, 1, 1, 2]))
        value_date = book_date + pd.Timedelta(days=lag)
        if value_date > end:  # clears next month -> genuinely in transit at month end
            truth_rows.append({"bank_key": None, "ledger_id": ledger_id, "scenario": "in_transit"})
            continue

        bank_ref = _format_ref(ref, rng)
        bank_amount = amount
        if scenario == "ref_typo":
            bank_ref = _typo_ref(ref, rng)
        elif scenario == "ref_missing":
            bank_ref = ""
        elif scenario == "amount_variance":
            if is_receipt:  # bank charge deducted from the incoming payment
                bank_amount = amount - float(rng.choice([5.0, 10.0, 15.0, 25.0]))
            else:           # FX / rounding difference on an outgoing payment
                bank_amount = amount - round(float(rng.uniform(0.5, 20.0)), 2)

        key = len(bank_rows)
        bank_rows.append({
            "bank_key": key,
            "value_date": value_date,
            "amount": round(bank_amount, 2),
            "bank_reference": bank_ref,
            "payer_payee": _bank_name(party),
            "narrative": str(rng.choice(["ACH CREDIT", "WIRE TRANSFER IN"] if is_receipt
                                        else ["ACH DEBIT", "WIRE TRANSFER OUT", "CHEQUE"])),
        })
        truth_rows.append({"bank_key": key, "ledger_id": ledger_id, "scenario": scenario})

    # duplicated bank feed lines (copies of exact matches)
    exact_keys = [t["bank_key"] for t in truth_rows if t["scenario"] == "exact"]
    for k in rng.choice(exact_keys, size=N_DUPLICATES, replace=False):
        dup = dict(bank_rows[int(k)])
        dup["bank_key"] = len(bank_rows)
        bank_rows.append(dup)
        # ledger_id = the ledger line the duplicated bank line belongs to
        orig_ledger = next(t["ledger_id"] for t in truth_rows if t["bank_key"] == int(k))
        truth_rows.append({"bank_key": dup["bank_key"], "ledger_id": orig_ledger, "scenario": "duplicate_bank"})

    # items only the bank knows about
    bank_only_templates = [
        ("BANK CHARGES", "", "SERVICE FEE", lambda: -round(float(rng.uniform(5, 60)), 2)),
        ("INTEREST", "", "INTEREST CREDIT", lambda: round(float(rng.uniform(10, 300)), 2)),
        ("UNKNOWN REMITTER", "", "ACH CREDIT", lambda: round(float(rng.uniform(200, 5000)), 2)),
        ("METRO WATER UTIL", "DD-UTIL", "DIRECT DEBIT", lambda: -round(float(rng.uniform(50, 900)), 2)),
    ]
    for _ in range(N_BANK_ONLY):
        payee, ref, narr, amt = bank_only_templates[int(rng.integers(0, len(bank_only_templates)))]
        bank_rows.append({
            "bank_key": len(bank_rows),
            "value_date": bdays[int(rng.integers(0, len(bdays)))],
            "amount": amt(),
            "bank_reference": ref,
            "payer_payee": payee,
            "narrative": narr,
        })
        truth_rows.append({"bank_key": bank_rows[-1]["bank_key"], "ledger_id": None, "scenario": "bank_only"})

    ledger = pd.DataFrame(ledger_rows).sort_values(["posting_date", "ledger_id"]).reset_index(drop=True)

    bank = pd.DataFrame(bank_rows).sort_values(["value_date", "bank_key"]).reset_index(drop=True)
    bank.insert(0, "bank_txn_id", [f"BK-{i + 1:05d}" for i in range(len(bank))])
    key_to_id = dict(zip(bank["bank_key"], bank["bank_txn_id"]))
    bank = bank.drop(columns="bank_key")

    truth = pd.DataFrame(truth_rows)
    truth["bank_txn_id"] = truth["bank_key"].map(key_to_id)
    truth = truth[["bank_txn_id", "ledger_id", "scenario"]]
    return ledger, bank, truth


def write(out_dir: Path, cfg: Config = DEFAULT) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger, bank, truth = generate(cfg)
    paths = {
        "ledger": out_dir / "ledger.csv",
        "bank": out_dir / "bank_statement.csv",
        "truth": out_dir / "ground_truth.csv",
    }
    ledger.to_csv(paths["ledger"], index=False, date_format="%Y-%m-%d")
    bank.to_csv(paths["bank"], index=False, date_format="%Y-%m-%d")
    truth.to_csv(paths["truth"], index=False)
    return paths


if __name__ == "__main__":
    for name, p in write(Path(__file__).resolve().parents[1] / "data").items():
        print(f"{name:>6}: {p}")
