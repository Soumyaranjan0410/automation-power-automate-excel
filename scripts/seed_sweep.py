"""Robustness check: matching accuracy on synthetic months generated with seeds 1..N.

    python scripts/seed_sweep.py [N]
"""
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from recon import generate_data  # noqa: E402
from recon.config import DEFAULT  # noqa: E402
from recon.matching import build_exceptions, match  # noqa: E402
from recon.reporting import evaluate  # noqa: E402


def main(n: int = 10) -> None:
    print("seed  pairs  precision%  recall%  duplicates_flagged")
    for seed in range(1, n + 1):
        cfg = replace(DEFAULT, seed=seed)
        ledger, bank, truth = generate_data.generate(cfg)
        matched, un_l, un_b, bank_prep = match(ledger, bank, cfg)
        exc = build_exceptions(matched, un_l, un_b, bank_prep, "2026-10-31", cfg)
        ev = evaluate(matched, exc, truth)
        print(f"{seed:>4}  {ev['true_pairs']:>5}  {ev['precision_pct']:>10}  {ev['recall_pct']:>7}  "
              f"{ev['duplicates_flagged_correctly']}/{ev['duplicates_seeded']}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 10)
