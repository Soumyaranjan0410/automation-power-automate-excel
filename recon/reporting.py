"""Reconciliation summary, accuracy check against ground truth, and outputs.

Outputs (all in the chosen output folder):
  matched_transactions.csv   one row per matched bank/ledger pair
  exceptions.csv             exception register for the finance team
  reconciliation_summary.csv metric/value pairs (easy to load in Excel / Power BI)
  reconciliation_summary.json same numbers, shaped for Power Automate "Parse JSON"
  summary_email.html         Outlook-friendly HTML body (inline styles only)
"""
from __future__ import annotations

import html
import json
from pathlib import Path

import pandas as pd

EXCEPTION_TYPES = ["UNMATCHED_BANK", "UNMATCHED_LEDGER", "POSSIBLE_DUPLICATE",
                   "AMOUNT_VARIANCE", "LOW_CONFIDENCE_MATCH"]


def build_summary(ledger, bank, matched, exceptions, period: str, opening_balance: float) -> dict:
    ledger_total = round(float(ledger["amount"].sum()), 2)
    bank_total = round(float(bank["amount"].sum()), 2)
    exc = exceptions if not exceptions.empty else pd.DataFrame(columns=["exception_type", "amount", "severity", "source"])

    unmatched_bank_sum = round(float(exc.loc[exc["source"] == "Bank", "amount"].sum()), 2)
    unmatched_ledger_sum = round(float(exc.loc[exc["source"] == "Ledger", "amount"].sum()), 2)
    variance_sum = round(float(matched["amount_diff"].sum()), 2)
    difference = round(bank_total - ledger_total, 2)
    explained = round(unmatched_bank_sum - unmatched_ledger_sum + variance_sum, 2)

    by_type = exc["exception_type"].value_counts()
    by_sev = exc["severity"].value_counts()
    n_match = len(matched)
    return {
        "period": period,
        "data_note": "Synthetic data generated for a portfolio demo",
        "bank_transactions": int(len(bank)),
        "ledger_transactions": int(len(ledger)),
        "matched_pairs": int(n_match),
        "matched_exact": int((matched["match_type"] == "exact").sum()),
        "matched_fuzzy": int((matched["match_type"] == "fuzzy").sum()),
        "bank_match_rate_pct": round(100 * n_match / len(bank), 1),
        "ledger_match_rate_pct": round(100 * n_match / len(ledger), 1),
        "exceptions_total": int(len(exc)),
        "exceptions_by_type": {t: int(by_type.get(t, 0)) for t in EXCEPTION_TYPES},
        "exceptions_by_severity": {s: int(by_sev.get(s, 0)) for s in ["High", "Medium", "Low"]},
        "opening_balance": opening_balance,
        "bank_closing_balance": round(opening_balance + bank_total, 2),
        "ledger_closing_balance": round(opening_balance + ledger_total, 2),
        "difference_bank_minus_ledger": difference,
        "explained_by_unmatched_bank": unmatched_bank_sum,
        "explained_by_unmatched_ledger": round(-unmatched_ledger_sum, 2),
        "explained_by_amount_variances": variance_sum,
        "unexplained_difference": round(difference - explained, 2),
        "requires_approval": bool(by_sev.get("High", 0) > 0),
    }


def evaluate(matched: pd.DataFrame, exceptions: pd.DataFrame, truth: pd.DataFrame) -> dict:
    """Compare predicted pairs with the generator's ground truth (synthetic data only).

    A duplicated bank line is identical to its original, so matching either
    copy to the ledger is correct; the other copy should be flagged as a
    POSSIBLE_DUPLICATE.
    """
    dups = truth[truth["scenario"] == "duplicate_bank"]
    real = truth[(truth["scenario"] != "duplicate_bank")].dropna(subset=["bank_txn_id", "ledger_id"])
    orig_by_ledger = dict(zip(real["ledger_id"], real["bank_txn_id"]))
    alias = {d: orig_by_ledger[l] for d, l in zip(dups["bank_txn_id"], dups["ledger_id"])}

    true_pairs = set(zip(real["bank_txn_id"], real["ledger_id"]))
    pred_pairs = {(alias.get(b, b), l) for b, l in zip(matched["bank_txn_id"], matched["ledger_id"])}
    tp = len(true_pairs & pred_pairs)

    flagged = set(exceptions.loc[exceptions["exception_type"] == "POSSIBLE_DUPLICATE", "transaction_id"])
    dup_ok = sum(1 for d, o in alias.items() if len({d, o} & flagged) == 1)
    return {
        "true_pairs": len(true_pairs),
        "predicted_pairs": len(pred_pairs),
        "correct_pairs": tp,
        "precision_pct": round(100 * tp / len(pred_pairs), 1) if pred_pairs else 0.0,
        "recall_pct": round(100 * tp / len(true_pairs), 1) if true_pairs else 0.0,
        "duplicates_seeded": len(alias),
        "duplicates_flagged_correctly": dup_ok,
        "scenario_counts": {k: int(v) for k, v in truth["scenario"].value_counts().sort_index().items()},
    }


def _fmt(x: float) -> str:
    return f"{x:,.2f}"


def render_email_html(summary: dict, exceptions: pd.DataFrame, top_n: int = 10) -> str:
    """Outlook-safe HTML (tables + inline styles, no external CSS or images)."""
    td = 'style="padding:6px 10px;border:1px solid #d0d7de;"'
    tdr = 'style="padding:6px 10px;border:1px solid #d0d7de;text-align:right;"'
    th = 'style="padding:6px 10px;border:1px solid #d0d7de;background:#1f3b57;color:#ffffff;text-align:left;"'
    sev_colour = {"High": "#b42318", "Medium": "#b54708", "Low": "#475467"}

    status_ok = summary["exceptions_by_severity"]["High"] == 0
    status = ("No high-severity exceptions - ready for sign-off" if status_ok
              else f"{summary['exceptions_by_severity']['High']} high-severity exception(s) - approval required")

    kpis = [
        ("Bank transactions", f"{summary['bank_transactions']:,}"),
        ("Ledger transactions", f"{summary['ledger_transactions']:,}"),
        ("Matched pairs (exact / fuzzy)",
         f"{summary['matched_pairs']:,} ({summary['matched_exact']:,} / {summary['matched_fuzzy']:,})"),
        ("Bank match rate", f"{summary['bank_match_rate_pct']}%"),
        ("Open exceptions", f"{summary['exceptions_total']:,}"),
        ("Bank closing balance", _fmt(summary["bank_closing_balance"])),
        ("Ledger closing balance", _fmt(summary["ledger_closing_balance"])),
        ("Difference (bank - ledger)", _fmt(summary["difference_bank_minus_ledger"])),
        ("Unexplained difference", _fmt(summary["unexplained_difference"])),
    ]
    kpi_rows = "".join(f"<tr><td {td}>{html.escape(k)}</td><td {tdr}><b>{html.escape(v)}</b></td></tr>" for k, v in kpis)

    type_rows = "".join(
        f"<tr><td {td}>{t}</td><td {tdr}>{n}</td></tr>" for t, n in summary["exceptions_by_type"].items()
    )

    top = exceptions.head(top_n) if not exceptions.empty else exceptions
    exc_rows = "".join(
        f"<tr><td {td}>{html.escape(r.exception_id)}</td>"
        f"<td {td}><span style=\"color:{sev_colour[r.severity]};font-weight:bold;\">{r.severity}</span></td>"
        f"<td {td}>{html.escape(r.exception_type)}</td>"
        f"<td {td}>{html.escape(str(r.transaction_id))}</td>"
        f"<td {td}>{pd.Timestamp(r.date):%Y-%m-%d}</td>"
        f"<td {tdr}>{_fmt(r.amount)}</td>"
        f"<td {td}>{html.escape(str(r.counterparty))}</td></tr>"
        for r in top.itertuples()
    )

    return f"""<!DOCTYPE html>
<html><body style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1d2939;">
<p style="background:#fff4e5;border-left:4px solid #b54708;padding:8px;">
Portfolio demo - all figures come from <b>synthetic data</b>.</p>
<h2 style="color:#1f3b57;margin-bottom:4px;">Bank reconciliation - {html.escape(summary['period'])}</h2>
<p style="margin-top:0;"><b>Status:</b> {html.escape(status)}</p>
<h3 style="color:#1f3b57;">Key figures</h3>
<table style="border-collapse:collapse;">{kpi_rows}</table>
<h3 style="color:#1f3b57;">Exceptions by type</h3>
<table style="border-collapse:collapse;"><tr><th {th}>Type</th><th {th}>Count</th></tr>{type_rows}</table>
<h3 style="color:#1f3b57;">Top {len(top)} exceptions (by severity, then amount)</h3>
<table style="border-collapse:collapse;">
<tr><th {th}>ID</th><th {th}>Severity</th><th {th}>Type</th><th {th}>Transaction</th><th {th}>Date</th><th {th}>Amount</th><th {th}>Counterparty</th></tr>
{exc_rows}
</table>
<p style="color:#475467;font-size:12px;">The full exception register is attached as exceptions.csv
and has been formatted in the reconciliation workbook. This message was generated automatically.</p>
</body></html>
"""


def write_outputs(out_dir: Path, matched, exceptions, summary: dict, evaluation: dict | None = None) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "matched": out_dir / "matched_transactions.csv",
        "exceptions": out_dir / "exceptions.csv",
        "summary_csv": out_dir / "reconciliation_summary.csv",
        "summary_json": out_dir / "reconciliation_summary.json",
        "email_html": out_dir / "summary_email.html",
    }
    matched.to_csv(paths["matched"], index=False, date_format="%Y-%m-%d")
    exceptions.to_csv(paths["exceptions"], index=False, date_format="%Y-%m-%d")

    flat = []
    for k, v in summary.items():
        if isinstance(v, dict):
            flat += [(f"{k}.{kk}", vv) for kk, vv in v.items()]
        else:
            flat.append((k, v))
    pd.DataFrame(flat, columns=["metric", "value"]).to_csv(paths["summary_csv"], index=False)

    payload = dict(summary)
    if evaluation is not None:
        payload["evaluation_vs_ground_truth"] = evaluation
    paths["summary_json"].write_text(json.dumps(payload, indent=2), encoding="utf-8")
    paths["email_html"].write_text(render_email_html(summary, exceptions), encoding="utf-8")
    return paths
