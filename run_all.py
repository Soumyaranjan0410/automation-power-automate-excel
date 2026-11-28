"""Run the whole reconciliation pipeline end to end.

    python run_all.py                 # generate synthetic data, reconcile, write outputs
    python run_all.py --seed 7        # different synthetic month
    python run_all.py --skip-generate # reconcile the CSVs already in data/ (e.g. your own files)

This is the part a Power Automate flow would trigger (see docs/POWER_AUTOMATE_FLOW.md).
"""
from __future__ import annotations

import argparse
import json
import time
from dataclasses import replace
from pathlib import Path

import pandas as pd

from recon import generate_data
from recon.config import DEFAULT
from recon.matching import build_exceptions, match
from recon.reporting import build_summary, evaluate, write_outputs

ROOT = Path(__file__).resolve().parent


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=DEFAULT.seed)
    ap.add_argument("--period", default=DEFAULT.period, help="YYYY-MM")
    ap.add_argument("--data-dir", type=Path, default=ROOT / "data")
    ap.add_argument("--out-dir", type=Path, default=ROOT / "output")
    ap.add_argument("--skip-generate", action="store_true", help="use existing CSVs in --data-dir")
    args = ap.parse_args(argv)
    cfg = replace(DEFAULT, seed=args.seed, period=args.period)

    t0 = time.perf_counter()
    if not args.skip_generate:
        print(f"[1/4] Generating synthetic data (seed={cfg.seed}, period={cfg.period}) -> {args.data_dir}")
        generate_data.write(args.data_dir, cfg)
    else:
        print(f"[1/4] Using existing data in {args.data_dir}")

    ledger = pd.read_csv(args.data_dir / "ledger.csv", dtype={"reference": str})
    bank = pd.read_csv(args.data_dir / "bank_statement.csv", dtype={"bank_reference": str})

    print(f"[2/4] Matching {len(bank)} bank lines to {len(ledger)} ledger lines")
    matched, un_l, un_b, bank_prep = match(ledger, bank, cfg)
    period_end = pd.Timestamp(f"{cfg.period}-01") + pd.offsets.MonthEnd(0)
    exceptions = build_exceptions(matched, un_l, un_b, bank_prep, period_end, cfg)

    print("[3/4] Building summary")
    summary = build_summary(ledger, bank, matched, exceptions, cfg.period, cfg.opening_balance)
    truth_path = args.data_dir / "ground_truth.csv"
    evaluation = evaluate(matched, exceptions, pd.read_csv(truth_path)) if truth_path.exists() else None

    print(f"[4/4] Writing outputs -> {args.out_dir}")
    paths = write_outputs(args.out_dir, matched, exceptions, summary, evaluation)

    print("\n=== Reconciliation summary (synthetic data) ===")
    keys = ["matched_pairs", "matched_exact", "matched_fuzzy", "bank_match_rate_pct",
            "exceptions_total", "exceptions_by_type", "exceptions_by_severity",
            "difference_bank_minus_ledger", "unexplained_difference", "requires_approval"]
    for k in keys:
        print(f"  {k}: {summary[k]}")
    if evaluation:
        print("=== Matching accuracy vs synthetic ground truth ===")
        print(f"  {json.dumps({k: v for k, v in evaluation.items() if k != 'scenario_counts'})}")
    print("Files:")
    for p in paths.values():
        print(f"  {p.relative_to(ROOT) if p.is_relative_to(ROOT) else p}")
    print(f"Done in {time.perf_counter() - t0:.1f}s")
    return {"summary": summary, "evaluation": evaluation, "paths": paths}


if __name__ == "__main__":
    main()
