"""Central configuration for the reconciliation pipeline.

All thresholds live here so that the matching rules are explicit and easy to
tune (and so the Power Automate design can reference the same values).
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    # --- synthetic data -----------------------------------------------------
    seed: int = 42
    period: str = "2026-10"          # reconciliation month (YYYY-MM)
    n_ledger: int = 400              # ledger (book) transactions to generate
    opening_balance: float = 250_000.00

    # --- matching rules -----------------------------------------------------
    exact_date_window_days: int = 3      # exact pass: same amount + same normalised ref
    fuzzy_date_window_days: int = 7      # fuzzy pass: candidate date window
    amount_tolerance_abs: float = 30.00  # fuzzy pass: absolute amount tolerance
    amount_tolerance_pct: float = 0.005  # ... or 0.5% of the amount, whichever is larger
    fuzzy_accept_threshold: float = 0.70 # min weighted score to accept a fuzzy match
    fuzzy_review_threshold: float = 0.85 # fuzzy matches below this are flagged for review

    # weights of the fuzzy score (must sum to 1)
    w_text: float = 0.5
    w_amount: float = 0.3
    w_date: float = 0.2

    # --- exception severity -------------------------------------------------
    high_value: float = 10_000.00
    medium_value: float = 1_000.00

    def amount_tolerance(self, amount: float) -> float:
        return max(self.amount_tolerance_abs, abs(amount) * self.amount_tolerance_pct)


DEFAULT = Config()
