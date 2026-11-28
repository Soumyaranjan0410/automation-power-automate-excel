"""Two-pass bank-to-ledger matching using only pandas + the standard library.

Pass 1 (exact): same amount to the cent, same *normalised* reference, value date
within `exact_date_window_days`. One-to-one, nearest date wins.

Pass 2 (fuzzy): for what is left, score every bank/ledger pair that is within
the amount tolerance and the fuzzy date window:

    score = w_text * text_similarity + w_amount * amount_closeness + w_date * date_closeness

    amount_closeness = 1 - (amount_gap / tolerance)^2,  date_closeness = 1 - day_gap / window

text_similarity uses difflib.SequenceMatcher on the normalised reference and on
the normalised counterparty name. Pairs are accepted greedily (best score first)
if score >= fuzzy_accept_threshold.

Everything left over, plus matched pairs that need a human look, becomes an
exception (see `build_exceptions`).
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

import pandas as pd

from .config import Config, DEFAULT

_NAME_SUFFIXES = r"\b(LTD|LIMITED|INC|PLC|LLC|CORP|CORPORATION|CO|GROUP)\b"


def normalize_ref(value) -> str:
    """'inv-10234 ' -> 'INV10234'. Empty/NaN -> ''."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return re.sub(r"[^A-Z0-9]", "", str(value).upper())


def normalize_name(value) -> str:
    """'Northwind Traders Ltd' -> 'NORTHWIND TRADERS'."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    s = re.sub(r"[^A-Z0-9 ]", "", str(value).upper())
    s = re.sub(_NAME_SUFFIXES, "", s)
    return re.sub(r"\s+", " ", s).strip()


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def name_similarity(ledger_name: str, bank_name: str) -> float:
    """Banks truncate names, so compare against the same-length prefix as well."""
    if not ledger_name or not bank_name:
        return 0.0
    return max(similarity(ledger_name, bank_name), similarity(ledger_name[: len(bank_name)], bank_name))


def text_similarity(l_ref: str, b_ref: str, l_name: str, b_name: str) -> float:
    # A name match alone is weaker evidence than a reference match -> 0.9 cap.
    return max(similarity(l_ref, b_ref), 0.9 * name_similarity(l_name, b_name))


def _prepare(ledger: pd.DataFrame, bank: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    ledger = ledger.copy()
    bank = bank.copy()
    ledger["posting_date"] = pd.to_datetime(ledger["posting_date"])
    bank["value_date"] = pd.to_datetime(bank["value_date"])
    ledger["_ref"] = ledger["reference"].map(normalize_ref)
    bank["_ref"] = bank["bank_reference"].map(normalize_ref)
    ledger["_name"] = ledger["counterparty"].map(normalize_name)
    bank["_name"] = bank["payer_payee"].map(normalize_name)
    ledger["_cents"] = (ledger["amount"] * 100).round().astype("int64")
    bank["_cents"] = (bank["amount"] * 100).round().astype("int64")
    return ledger, bank


def exact_pass(ledger: pd.DataFrame, bank: pd.DataFrame, cfg: Config) -> list[dict]:
    """Return list of match dicts for exact (amount + normalised reference) matches."""
    index: dict[tuple[int, str], list[int]] = {}
    for li, row in ledger.iterrows():
        if row["_ref"]:
            index.setdefault((row["_cents"], row["_ref"]), []).append(li)

    used_ledger: set[int] = set()
    matches = []
    for bi, b in bank.sort_values("value_date").iterrows():
        candidates = [li for li in index.get((b["_cents"], b["_ref"]), []) if li not in used_ledger]
        best, best_gap = None, None
        for li in candidates:
            gap = abs((b["value_date"] - ledger.at[li, "posting_date"]).days)
            if gap <= cfg.exact_date_window_days and (best_gap is None or gap < best_gap):
                best, best_gap = li, gap
        if best is not None:
            used_ledger.add(best)
            matches.append({"bank_idx": bi, "ledger_idx": best, "match_type": "exact", "score": 1.0})
    return matches


def fuzzy_pass(ledger: pd.DataFrame, bank: pd.DataFrame, cfg: Config) -> list[dict]:
    """Score remaining pairs and accept greedily, best score first."""
    pairs = []
    for bi, b in bank.iterrows():
        for li, l in ledger.iterrows():
            if (b["amount"] > 0) != (l["amount"] > 0):
                continue
            amount_gap = abs(b["amount"] - l["amount"])
            tol = cfg.amount_tolerance(l["amount"])
            if amount_gap > tol:
                continue
            day_gap = abs((b["value_date"] - l["posting_date"]).days)
            if day_gap > cfg.fuzzy_date_window_days:
                continue
            text = text_similarity(l["_ref"], b["_ref"], l["_name"], b["_name"])
            # quadratic amount closeness: small fees/FX gaps are penalised gently,
            # gaps near the tolerance limit heavily
            score = (cfg.w_text * text
                     + cfg.w_amount * (1 - (amount_gap / tol) ** 2)
                     + cfg.w_date * (1 - day_gap / cfg.fuzzy_date_window_days))
            pairs.append((round(score, 4), bi, li))

    pairs.sort(key=lambda p: (-p[0], p[1], p[2]))
    used_b, used_l, matches = set(), set(), []
    for score, bi, li in pairs:
        if score < cfg.fuzzy_accept_threshold:
            break
        if bi in used_b or li in used_l:
            continue
        used_b.add(bi)
        used_l.add(li)
        matches.append({"bank_idx": bi, "ledger_idx": li, "match_type": "fuzzy", "score": score})
    return matches


def match(ledger: pd.DataFrame, bank: pd.DataFrame, cfg: Config = DEFAULT):
    """Run both passes.

    Returns (matched, unmatched_ledger, unmatched_bank, bank_prepared).
    `matched` has one row per bank/ledger pair with date and amount
    differences; `bank_prepared` is the bank table with the normalised helper
    columns, used for duplicate detection.
    """
    ledger, bank = _prepare(ledger, bank)

    exact = exact_pass(ledger, bank, cfg)
    rest_l = ledger.drop(index=[m["ledger_idx"] for m in exact])
    rest_b = bank.drop(index=[m["bank_idx"] for m in exact])
    fuzzy = fuzzy_pass(rest_l, rest_b, cfg)
    all_matches = exact + fuzzy

    rows = []
    for m in all_matches:
        b, l = bank.loc[m["bank_idx"]], ledger.loc[m["ledger_idx"]]
        rows.append({
            "bank_txn_id": b["bank_txn_id"],
            "ledger_id": l["ledger_id"],
            "match_type": m["match_type"],
            "match_score": round(float(m["score"]), 3),
            "value_date": b["value_date"],
            "posting_date": l["posting_date"],
            "date_diff_days": int((b["value_date"] - l["posting_date"]).days),
            "bank_amount": float(b["amount"]),
            "ledger_amount": float(l["amount"]),
            "amount_diff": round(float(b["amount"] - l["amount"]), 2),
            "bank_reference": b["bank_reference"] if isinstance(b["bank_reference"], str) else "",
            "ledger_reference": l["reference"],
            "counterparty": l["counterparty"],
        })
    matched = pd.DataFrame(rows).sort_values(["value_date", "bank_txn_id"]).reset_index(drop=True)

    matched_l = {m["ledger_idx"] for m in all_matches}
    matched_b = {m["bank_idx"] for m in all_matches}
    unmatched_ledger = ledger.drop(index=list(matched_l))
    unmatched_bank = bank.drop(index=list(matched_b))
    return matched, unmatched_ledger, unmatched_bank, bank


def _severity(amount: float, cfg: Config) -> str:
    a = abs(amount)
    if a >= cfg.high_value:
        return "High"
    if a >= cfg.medium_value:
        return "Medium"
    return "Low"


SUGGESTED_ACTION = {
    "UNMATCHED_LEDGER": "Confirm item is in transit / outstanding; chase if older than 5 days",
    "UNMATCHED_BANK": "Identify source; post bank charge/interest or raise query with bank",
    "POSSIBLE_DUPLICATE": "Check with bank for duplicate posting; request reversal if confirmed",
    "AMOUNT_VARIANCE": "Post difference to bank charges / FX, or query with counterparty",
    "LOW_CONFIDENCE_MATCH": "Review the suggested pairing and confirm or reject",
}


def build_exceptions(matched, unmatched_ledger, unmatched_bank, bank_all, period_end, cfg: Config = DEFAULT):
    """Turn matching leftovers into an exception register (one row per item)."""
    period_end = pd.Timestamp(period_end)
    rows = []

    # bank lines that look like a duplicate of an already-matched line
    matched_ids = set(matched["bank_txn_id"])
    matched_bank = bank_all[bank_all["bank_txn_id"].isin(matched_ids)]
    for _, b in unmatched_bank.iterrows():
        twins = matched_bank[
            (matched_bank["_cents"] == b["_cents"])
            & ((matched_bank["value_date"] - b["value_date"]).abs().dt.days <= cfg.exact_date_window_days)
            & ((matched_bank["_ref"] == b["_ref"]) | (matched_bank["_name"] == b["_name"]))
        ]
        is_dup = len(twins) > 0
        rows.append({
            "exception_type": "POSSIBLE_DUPLICATE" if is_dup else "UNMATCHED_BANK",
            "source": "Bank",
            "transaction_id": b["bank_txn_id"],
            "related_id": twins.iloc[0]["bank_txn_id"] if is_dup else "",
            "date": b["value_date"],
            "amount": float(b["amount"]),
            "difference": float(b["amount"]),
            "reference": b["bank_reference"] if isinstance(b["bank_reference"], str) else "",
            "counterparty": b["payer_payee"],
            "detail": b["narrative"],
        })

    for _, l in unmatched_ledger.iterrows():
        rows.append({
            "exception_type": "UNMATCHED_LEDGER",
            "source": "Ledger",
            "transaction_id": l["ledger_id"],
            "related_id": "",
            "date": l["posting_date"],
            "amount": float(l["amount"]),
            "difference": -float(l["amount"]),
            "reference": l["reference"],
            "counterparty": l["counterparty"],
            "detail": l["gl_account"],
        })

    for _, m in matched.iterrows():
        if m["amount_diff"] != 0:
            etype = "AMOUNT_VARIANCE"
        elif m["match_type"] == "fuzzy" and m["match_score"] < cfg.fuzzy_review_threshold:
            etype = "LOW_CONFIDENCE_MATCH"
        else:
            continue
        rows.append({
            "exception_type": etype,
            "source": "Matched pair",
            "transaction_id": m["bank_txn_id"],
            "related_id": m["ledger_id"],
            "date": m["value_date"],
            "amount": m["bank_amount"],
            "difference": m["amount_diff"],
            "reference": m["bank_reference"] or m["ledger_reference"],
            "counterparty": m["counterparty"],
            "detail": f"{m['match_type']} match, score {m['match_score']:.2f}, ledger ref {m['ledger_reference']}",
        })

    exc = pd.DataFrame(rows)
    if exc.empty:
        return exc
    exc["date"] = pd.to_datetime(exc["date"])
    exc["severity"] = [
        "High" if t == "POSSIBLE_DUPLICATE" and abs(a) >= cfg.medium_value else _severity(a, cfg)
        for t, a in zip(exc["exception_type"], exc["amount"])
    ]
    exc["age_days"] = (period_end - exc["date"]).dt.days.clip(lower=0)
    exc["suggested_action"] = exc["exception_type"].map(SUGGESTED_ACTION)
    sev_order = {"High": 0, "Medium": 1, "Low": 2}
    exc = (exc.assign(_s=exc["severity"].map(sev_order), _a=-exc["amount"].abs())
              .sort_values(["_s", "_a", "transaction_id"]).drop(columns=["_s", "_a"])
              .reset_index(drop=True))
    exc.insert(0, "exception_id", [f"EX-{i + 1:04d}" for i in range(len(exc))])
    exc["status"] = "Open"
    return exc
