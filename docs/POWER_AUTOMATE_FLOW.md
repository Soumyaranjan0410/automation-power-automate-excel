# Power Automate cloud flow design: Monthly Bank Reconciliation

> **Status: design document.** This flow is a deployment design for Microsoft 365 and is
> **not** runnable from this repository. The Python reconciliation and the Office Script it
> calls are in this repo; the flow itself has to be built in a Power Automate environment.
> Screenshots are placeholders until it is deployed in a test tenant.

## 1. Goal

When the month-end bank statement lands in SharePoint, the flow should run the reconciliation
with no manual steps. It then formats the exception register in Excel and sends the finance team a
summary. A controller approves the result whenever high-severity exceptions exist.

```
 SharePoint / OneDrive            Python (this repo)               Excel Online           Teams / Outlook
 ───────────────────────          ──────────────────               ────────────           ───────────────
 bank_statement_YYYY-MM.csv ─┐
 ledger_YYYY-MM.csv ─────────┴─► run_all.py --skip-generate ─► exceptions.csv ─► Office Script ─► summary email
                                                               summary.json  ─► (format + Summary) ─► Teams post
                                                               summary_email.html                    ─► Approval (if High > 0)
```

## 2. Folder convention (SharePoint document library `Finance`)

| Folder | Content |
|---|---|
| `/BankRec/Inbox` | Uploads: `bank_statement_2026-10.csv`, `ledger_2026-10.csv` (ERP extract) |
| `/BankRec/2026-10/Output` | Python outputs (`exceptions.csv`, `reconciliation_summary.json`, `summary_email.html`, `matched_transactions.csv`) |
| `/BankRec/2026-10/Recon_2026-10.xlsx` | Workbook formatted by the Office Script |
| `/BankRec/Templates/Recon_Template.xlsx` | Empty workbook copied each month |
| `/BankRec/Approved` | Signed-off workbooks |

## 3. Where Python runs (pick one)

Cloud flows cannot run Python directly, so this design shows two options:

| Option | How | Licence note |
|---|---|---|
| **A. Desktop flow (recommended for a small team)** | Power Automate for desktop on a VM/PC that syncs the SharePoint library with OneDrive. The desktop flow copies the two inbox files to `data\ledger.csv` / `data\bank_statement.csv`, then runs `python run_all.py --skip-generate --period %Period% --out-dir "<synced>\BankRec\%Period%\Output"` | "Run a flow built with Power Automate for desktop" is a premium action (unattended runs need an unattended RPA licence). |
| B. Azure Function | Wrap `recon.matching` + `recon.reporting` in an HTTP-triggered Python Azure Function that reads and writes the files through Microsoft Graph. The flow calls it with the HTTP action. | HTTP connector is premium, and Azure consumption costs apply. |

The rest of the flow is identical for both options. The cloud flow only reads the output files.

## 4. Flow step by step

Flow name: `Finance - Monthly Bank Reconciliation`. Action names are given in `code` because
the expressions refer to them (spaces become `_`).

### Step 1: Trigger, `When a file is created in a folder` (SharePoint)

* Site: Finance site, Folder: `/Finance/BankRec/Inbox`
* **Trigger condition** (Settings → Trigger conditions), so the flow only fires for the bank statement and not for the ledger extract or any other file:

```
@and(
  startsWith(triggerOutputs()?['headers']?['x-ms-file-name'], 'bank_statement_'),
  endsWith(toLower(triggerOutputs()?['headers']?['x-ms-file-name']), '.csv')
)
```

### Step 2: `Initialize variable` ×3

| Name | Type | Value (expression) |
|---|---|---|
| `varFileName` | String | `triggerOutputs()?['headers']?['x-ms-file-name']` |
| `varPeriod` | String | `replace(replace(variables('varFileName'), 'bank_statement_', ''), '.csv', '')` → `2026-10` |
| `varRunFolder` | String | `concat('/Finance/BankRec/', variables('varPeriod'))` |

Add a guard `Condition`: `length(variables('varPeriod'))` is equal to `7`. Otherwise terminate with status *Failed* and the message
`concat('Unexpected file name: ', variables('varFileName'))`.

### Step 3: `Scope: Try`

Steps 3a to 3h all sit inside this scope so that one error handler covers them (step 4).

**3a. `Get_ledger_metadata`**, `Get file metadata using path`
Path: `concat('/Finance/BankRec/Inbox/ledger_', variables('varPeriod'), '.csv')`.
If the ERP extract is missing this action fails and the Catch scope tells the team.

**3b. `Run_reconciliation`**, Option A: `Run a flow built with Power Automate for desktop`
* Desktop flow: `BankRec_RunPython`, Run mode: unattended
* Inputs: `Period = variables('varPeriod')`
* Desktop flow outline: *Copy file* ×2 → *Run DOS command* `python run_all.py --skip-generate ...` → *If* `%CommandErrorOutput%` is not empty → *Throw error*.
* Output variable `ExitCode`. Add a condition in the cloud flow: `outputs('Run_reconciliation')?['body/ExitCode']` is equal to `0`.

**3c. `Get_summary_json`**, `Get file content using path`
Path: `concat(variables('varRunFolder'), '/Output/reconciliation_summary.json')`

**3d. `Parse_summary`**, `Parse JSON`
* Content: `base64ToString(body('Get_summary_json')?['$content'])`
  (SharePoint returns files as `{"$content-type": ..., "$content": <base64>}`. If your test run
  shows plain text in `body`, use `body('Get_summary_json')` instead.)
* Schema, abridged (generate the full one with *Use sample payload* from `output/reconciliation_summary.json`):

```json
{
  "type": "object",
  "properties": {
    "period": {"type": "string"},
    "bank_transactions": {"type": "integer"},
    "matched_pairs": {"type": "integer"},
    "bank_match_rate_pct": {"type": "number"},
    "exceptions_total": {"type": "integer"},
    "exceptions_by_severity": {
      "type": "object",
      "properties": {"High": {"type": "integer"}, "Medium": {"type": "integer"}, "Low": {"type": "integer"}}
    },
    "difference_bank_minus_ledger": {"type": "number"},
    "unexplained_difference": {"type": "number"},
    "requires_approval": {"type": "boolean"}
  }
}
```

**3e. `Copy_template`**, `Copy file` (SharePoint)
`/BankRec/Templates/Recon_Template.xlsx` → `variables('varRunFolder')`, then rename to
`concat('Recon_', variables('varPeriod'), '.xlsx')` (If another file is already there: *Replace*).

**3f. `Get_exceptions_csv`**, `Get file content using path`
Path: `concat(variables('varRunFolder'), '/Output/exceptions.csv')`

**3g. `Format_exception_report`**, Excel Online (Business) → `Run script`
* Location/Library: Finance site / Documents
* File: `concat(variables('varRunFolder'), '/Recon_', variables('varPeriod'), '.xlsx')`
* Script: `FormatExceptionReport` (from [`office-scripts/FormatExceptionReport.ts`](../office-scripts/FormatExceptionReport.ts))
* `csvText`: `base64ToString(body('Get_exceptions_csv')?['$content'])`
* `summaryJson`: `base64ToString(body('Get_summary_json')?['$content'])`
* The script returns `{ totalExceptions, highSeverity, totalAbsAmountOpen, requiresApproval }`.
  Read it with `outputs('Format_exception_report')?['body/result/highSeverity']`.

**3h. `Get_email_html`**, `Get file content using path`
Path: `concat(variables('varRunFolder'), '/Output/summary_email.html')`

### Step 4: `Scope: Catch` (Configure run after: Try *has failed* or *has timed out*)

`Post message in a chat or channel` → Finance Ops channel:

```
concat('⚠️ Bank reconciliation for ', variables('varPeriod'),
       ' failed. Run details: ',
       'https://make.powerautomate.com/environments/', workflow()?['tags']?['environmentName'],
       '/flows/', workflow()?['name'], '/runs/', workflow()?['run']?['name'])
```

Then `Terminate` with status *Failed*.

### Step 5: Notify (runs after Try *is successful*)

**5a. `Send_summary_email`**, Office 365 Outlook → `Send an email (V2)`
* To: finance distribution list (configure in an environment variable, never hard-code addresses)
* Subject:
  ```
  concat('[Bank Rec ', variables('varPeriod'), '] ',
         body('Parse_summary')?['exceptions_total'], ' exceptions, ',
         if(body('Parse_summary')?['requires_approval'], 'APPROVAL REQUIRED', 'ready for sign-off'))
  ```
* Body (switch the editor to code view `</>`): `base64ToString(body('Get_email_html')?['$content'])`
* Attachments: name `exceptions.csv`, content `body('Get_exceptions_csv')`
* Importance: `if(greater(body('Parse_summary')?['exceptions_by_severity']?['High'], 0), 'High', 'Normal')`

**5b. `Post_Teams_summary`**, `Post message in a chat or channel` (Flow bot → Channel)

```
concat('📊 <b>Bank reconciliation ', variables('varPeriod'), '</b><br>',
       'Match rate: ', string(body('Parse_summary')?['bank_match_rate_pct']), '%<br>',
       'Exceptions: ', string(body('Parse_summary')?['exceptions_total']),
       ' (High ', string(body('Parse_summary')?['exceptions_by_severity']?['High']), ')<br>',
       'Bank − ledger: ', formatNumber(body('Parse_summary')?['difference_bank_minus_ledger'], 'N2'), '<br>',
       'Unexplained: ', formatNumber(body('Parse_summary')?['unexplained_difference'], 'N2'))
```

### Step 6: Approval gate

**6a. `Condition_needs_approval`**

```
or(
  equals(body('Parse_summary')?['requires_approval'], true),
  greater(max(body('Parse_summary')?['unexplained_difference'],
              mul(-1, body('Parse_summary')?['unexplained_difference'])), 0.005)
)
```

(The workflow expression language has no `abs()`, so `max(x, -x)` stands in for it. A non-zero
unexplained difference means rows were lost or counted twice, so it always forces a review.)

**If yes → 6b. `Start_and_wait_for_an_approval`**
* Type: *Approve/Reject – First to respond*
* Title: `concat('Bank reconciliation ', variables('varPeriod'), ' – sign-off')`
* Assigned to: Financial Controller (environment variable)
* Details (Markdown):
  ```
  concat('**Exceptions:** ', string(body('Parse_summary')?['exceptions_total']),
         '  \n**High severity:** ', string(outputs('Format_exception_report')?['body/result/highSeverity']),
         '  \n**Open amount (abs):** ', formatNumber(outputs('Format_exception_report')?['body/result/totalAbsAmountOpen'], 'N2'),
         '  \n**Unexplained difference:** ', formatNumber(body('Parse_summary')?['unexplained_difference'], 'N2'))
  ```
* Item link: the workbook URL. Add a `Get file properties` action on the copied workbook and use its *Link to item* dynamic content.

**6c. `Condition_approved`**: `equals(body('Start_and_wait_for_an_approval')?['outcome'], 'Approve')`
* **Yes:** `Move file` workbook → `/BankRec/Approved`, then post to Teams:
  `concat('✅ Approved by ', body('Start_and_wait_for_an_approval')?['responses'][0]?['responder']?['displayName'])`
* **No:** post to Teams with the reviewer's comment:
  `concat('❌ Rejected: ', coalesce(body('Start_and_wait_for_an_approval')?['responses'][0]?['comments'], 'no comment'))`
  The workbook stays in the period folder for rework.

**If no (no high-severity items) →** move the workbook to `/BankRec/Approved` with the note "auto sign-off, no high-severity exceptions".

## 5. Configuration and good practice

* **Environment variables** for the site URL, folder paths, recipients and approver. Put the flow in a **solution** so it can move from Dev to Test to Prod.
* **Connection references**, never personal connections, for production. Run under a service account.
* **Concurrency control** on the trigger = 1, so two uploads cannot reconcile the same period in parallel.
* **Retry policy** on SharePoint actions: exponential, 4 retries.
* **Idempotency:** the Office Script recreates its sheets, and the Python run overwrites its outputs, so a rerun is safe.
* **Limits:** Office Scripts called from Power Automate have time-out and payload-size limits.
  Check the current Microsoft documentation. For very large statements, have Python write
  the workbook (or split the CSV) rather than passing the whole file as a parameter.
* **Audit trail:** the approval history plus the dated `Output` folder serve as evidence for each month.

## 6. Screenshots

- TODO: add screenshot – flow overview in the Power Automate designer (`docs/screenshots/flow_overview.png`)
- TODO: add screenshot – trigger condition settings (`docs/screenshots/trigger_condition.png`)
- TODO: add screenshot – Run script action with parameters (`docs/screenshots/run_script_action.png`)
- TODO: add screenshot – approval card in Teams (`docs/screenshots/teams_approval.png`)
- TODO: add screenshot – successful run history (`docs/screenshots/run_history.png`)
