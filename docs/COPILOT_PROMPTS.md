# Microsoft Copilot prompts for analysing the reconciliation outputs

These prompts are meant for **Copilot in Excel** (on the `tblExceptions` table that
`FormatExceptionReport.ts` creates), **Copilot in Outlook/Teams** and **Microsoft 365 Copilot Chat**.
They are suggestions written for this portfolio project and were not run against a live tenant.
Copilot's answers can be wrong. Check every figure against the workbook before it goes into a
sign-off, and keep to your organisation's data-handling policy.

> Copilot in Excel needs the data in a formatted **table** in a file saved to OneDrive/SharePoint.
> The Office Script already creates the `tblExceptions` table.

## 1. Copilot in Excel, on the `Exceptions` sheet

**Triage overview**
> Summarise tblExceptions by exception_type and severity: count of items and sum of the absolute value of amount. Show the result as a PivotTable on a new sheet, sorted by total amount descending.

**Ageing**
> Add a column called age_bucket to tblExceptions that groups age_days into "0-7", "8-14", "15-30" and ">30". Then show the count and the total absolute amount of open items per bucket and severity.

**Focus list**
> Highlight the rows where severity is High or the absolute value of amount is above 5,000. Then list the top 10 by absolute amount with their suggested_action.

**Counterparty patterns**
> Which counterparties appear more than once in tblExceptions? For each one, show the exception types and the total difference. Are there counterparties whose bank charges keep showing up as AMOUNT_VARIANCE?

**Variance explanation**
> Filter to exception_type = AMOUNT_VARIANCE. What are the most common difference values, and do they look like fixed bank fees or like FX/rounding differences? Suggest a journal entry description for each group.

**Duplicate check**
> For the POSSIBLE_DUPLICATE rows, show the transaction_id next to its related_id together with the amounts and dates, so I can confirm that they really are duplicates.

**Chart**
> Create a clustered bar chart of the total absolute amount by exception_type, split by severity.

## 2. Copilot in Excel, on the `Summary` sheet

> Explain in three bullet points what the difference between the bank and ledger closing balances consists of, using the rows on this sheet. Confirm whether the unexplained difference is zero.

## 3. Copilot in Outlook, on the automated summary email

> Draft a short reply to the finance team. Thank them, list the three highest-value open exceptions from this email with an owner placeholder for each, and ask for updates by Friday. Keep a neutral, professional tone.

## 4. Microsoft 365 Copilot Chat, referencing the files

Attach or reference `/Finance/BankRec/<period>/Recon_<period>.xlsx` with "/":

> Using /Recon_2026-10.xlsx, write a month-end reconciliation commentary for the financial controller: match rate, number and value of open exceptions by type, items that need action before close, and any risks. Do not include figures that are not in the file.

> Compare /Recon_2026-09.xlsx and /Recon_2026-10.xlsx. Did the number of UNMATCHED_LEDGER items older than 14 days go up or down? Which items carried over from last month?

## 5. Copilot in Teams, in the Finance Ops channel thread

> Summarise this thread about the October bank reconciliation: what was approved, what was rejected and why, and which exceptions still have no owner.

## Prompting tips

* Name the **table and the columns exactly** (`tblExceptions`, `exception_type`, `age_days`). Copilot is more reliable with explicit names.
* Ask for a **new sheet / PivotTable** rather than in-place edits, so the formatted register stays untouched.
* Say **"do not include figures that are not in the file"** in narrative prompts to reduce hallucinated numbers.
* Treat Copilot output as a **draft**. The reconciliation numbers come from the Python run and are recorded in `reconciliation_summary.json`.
