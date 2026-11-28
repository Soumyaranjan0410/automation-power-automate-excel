/**
 * Office Script: FormatExceptionReport
 *
 * Loads the reconciliation exception register (CSV text) into an "Exceptions"
 * sheet, turns it into a formatted Excel table and writes a "Summary" sheet
 * from the reconciliation_summary.json produced by the Python step.
 *
 * Designed to be called from Power Automate:
 *   Excel Online (Business) > "Run script"
 *     csvText     = content of output/exceptions.csv
 *     summaryJson = content of output/reconciliation_summary.json
 * It returns counts that the flow uses for routing (approval / notification).
 *
 * Can also be run manually in Excel on the web (Automate tab) by pasting the
 * CSV/JSON into the parameter prompts.
 *
 * Personal portfolio project - designed for Microsoft 365, tested only against
 * the synthetic outputs of this repository.
 */

interface ReconSummary {
  period: string;
  bank_transactions: number;
  ledger_transactions: number;
  matched_pairs: number;
  matched_exact: number;
  matched_fuzzy: number;
  bank_match_rate_pct: number;
  exceptions_total: number;
  exceptions_by_type: { [key: string]: number };
  exceptions_by_severity: { [key: string]: number };
  bank_closing_balance: number;
  ledger_closing_balance: number;
  difference_bank_minus_ledger: number;
  unexplained_difference: number;
  requires_approval: boolean;
}

interface ScriptResult {
  totalExceptions: number;
  highSeverity: number;
  totalAbsAmountOpen: number;
  requiresApproval: boolean;
}

const EXCEPTIONS_SHEET = "Exceptions";
const SUMMARY_SHEET = "Summary";
const TABLE_NAME = "tblExceptions";
const NUMERIC_COLUMNS = ["amount", "difference", "age_days"];
const MONEY_FORMAT = "#,##0.00;[Red]-#,##0.00";

function main(workbook: ExcelScript.Workbook, csvText: string, summaryJson: string): ScriptResult {
  const rows = parseCsv(csvText);
  if (rows.length < 2) {
    throw new Error("Exception CSV is empty - nothing to format.");
  }
  const header = rows[0];
  const width = header.length;

  // Convert numeric columns from text so Excel can sum / sort them.
  const numericIdx = NUMERIC_COLUMNS.map((c) => header.indexOf(c)).filter((i) => i >= 0);
  const values: (string | number)[][] = rows.map((r, rowNo) => {
    const padded: (string | number)[] = [];
    for (let c = 0; c < width; c++) {
      const cell = c < r.length ? r[c] : "";
      padded.push(rowNo > 0 && numericIdx.indexOf(c) >= 0 && cell !== "" ? Number(cell) : cell);
    }
    return padded;
  });

  // --- Exceptions sheet (recreated on every run so the script is idempotent) ---
  const sheet = recreateSheet(workbook, EXCEPTIONS_SHEET);
  const dataRange = sheet.getRangeByIndexes(0, 0, values.length, width);
  dataRange.setValues(values);

  const table = sheet.addTable(dataRange, true);
  table.setName(TABLE_NAME);
  table.setPredefinedTableStyle("TableStyleMedium2");

  setColumnFormat(table, "amount", MONEY_FORMAT);
  setColumnFormat(table, "difference", MONEY_FORMAT);
  setColumnFormat(table, "age_days", "0");
  setColumnFormat(table, "date", "yyyy-mm-dd");

  // Severity colour coding (conditional formats keep working after edits/sorts).
  const severity = table.getColumnByName("severity");
  if (severity) {
    const sevRange = severity.getRangeBetweenHeaderAndTotal();
    addTextHighlight(sevRange, "High", "#FDE2E1", "#B42318");
    addTextHighlight(sevRange, "Medium", "#FEF0C7", "#B54708");
    addTextHighlight(sevRange, "Low", "#F2F4F7", "#475467");
  }

  // Status column becomes a drop-down the reviewers update.
  const status = table.getColumnByName("status");
  if (status) {
    status.getRangeBetweenHeaderAndTotal().getDataValidation().setRule({
      list: { inCellDropDown: true, source: "Open,In review,Resolved,Written off" },
    });
  }

  sheet.getFreezePanes().freezeRows(1);
  const used = sheet.getUsedRange();
  used.getFormat().autofitColumns();
  // Keep long free-text columns readable.
  ["detail", "suggested_action"].forEach((name) => {
    const col = table.getColumnByName(name);
    if (col) {
      col.getRange().getFormat().setColumnWidth(260);
      col.getRange().getFormat().setWrapText(true);
    }
  });

  // --- Summary sheet ---
  const summary = JSON.parse(summaryJson) as ReconSummary;
  writeSummary(workbook, summary);
  sheet.activate();

  // --- Return values for the flow ---
  const sevIdx = header.indexOf("severity");
  const amtIdx = header.indexOf("amount");
  let high = 0;
  let totalAbs = 0;
  for (let r = 1; r < values.length; r++) {
    if (values[r][sevIdx] === "High") high++;
    totalAbs += Math.abs(Number(values[r][amtIdx]) || 0);
  }
  return {
    totalExceptions: values.length - 1,
    highSeverity: high,
    totalAbsAmountOpen: Math.round(totalAbs * 100) / 100,
    requiresApproval: summary.requires_approval,
  };
}

function writeSummary(workbook: ExcelScript.Workbook, s: ReconSummary): void {
  const sheet = recreateSheet(workbook, SUMMARY_SHEET);
  const rows: (string | number)[][] = [
    ["Bank reconciliation summary", ""],
    ["Period", s.period],
    ["Data", "Synthetic (portfolio demo)"],
    ["", ""],
    ["Bank transactions", s.bank_transactions],
    ["Ledger transactions", s.ledger_transactions],
    ["Matched pairs", s.matched_pairs],
    ["  of which exact", s.matched_exact],
    ["  of which fuzzy", s.matched_fuzzy],
    ["Bank match rate %", s.bank_match_rate_pct],
    ["Open exceptions", s.exceptions_total],
    ["Bank closing balance", s.bank_closing_balance],
    ["Ledger closing balance", s.ledger_closing_balance],
    ["Difference (bank - ledger)", s.difference_bank_minus_ledger],
    ["Unexplained difference", s.unexplained_difference],
    ["Requires approval", s.requires_approval ? "Yes" : "No"],
    ["", ""],
    ["Exceptions by type", "Count"],
  ];
  Object.keys(s.exceptions_by_type).forEach((k) => rows.push([k, s.exceptions_by_type[k]]));
  rows.push(["", ""], ["Exceptions by severity", "Count"]);
  Object.keys(s.exceptions_by_severity).forEach((k) => rows.push([k, s.exceptions_by_severity[k]]));

  const range = sheet.getRangeByIndexes(0, 0, rows.length, 2);
  range.setValues(rows);
  sheet.getRange("A1").getFormat().getFont().setBold(true);
  sheet.getRange("A1").getFormat().getFont().setSize(14);
  sheet.getRange("B12:B15").setNumberFormat(MONEY_FORMAT);
  rows.forEach((r, i) => {
    if (r[1] === "Count") {
      const hdr = sheet.getRangeByIndexes(i, 0, 1, 2);
      hdr.getFormat().getFont().setBold(true);
      hdr.getFormat().getFill().setColor("#1F3B57");
      hdr.getFormat().getFont().setColor("#FFFFFF");
    }
  });
  // Flag a non-zero unexplained difference in red - it means rows were lost or double counted.
  if (Math.abs(s.unexplained_difference) > 0.005) {
    sheet.getRange("B15").getFormat().getFill().setColor("#FDE2E1");
  }
  range.getFormat().autofitColumns();
}

function recreateSheet(workbook: ExcelScript.Workbook, name: string): ExcelScript.Worksheet {
  const existing = workbook.getWorksheet(name);
  if (existing) {
    existing.delete();
  }
  return workbook.addWorksheet(name);
}

function setColumnFormat(table: ExcelScript.Table, column: string, format: string): void {
  const col = table.getColumnByName(column);
  if (col) {
    col.getRangeBetweenHeaderAndTotal().setNumberFormat(format);
  }
}

function addTextHighlight(range: ExcelScript.Range, text: string, fill: string, font: string): void {
  const cf = range.addConditionalFormat(ExcelScript.ConditionalFormatType.containsText).getTextComparison();
  cf.setRule({ operator: ExcelScript.ConditionalTextOperator.contains, text: text });
  cf.getFormat().getFill().setColor(fill);
  cf.getFormat().getFont().setColor(font);
  cf.getFormat().getFont().setBold(true);
}

/** Minimal RFC 4180 CSV parser (handles quoted fields, embedded commas, "" escapes, CRLF). */
function parseCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;
  const src = text.replace(/^﻿/, "");
  for (let i = 0; i < src.length; i++) {
    const ch = src[i];
    if (inQuotes) {
      if (ch === '"') {
        if (src[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === ",") {
      row.push(field);
      field = "";
    } else if (ch === "\n" || ch === "\r") {
      if (ch === "\r" && src[i + 1] === "\n") i++;
      row.push(field);
      if (row.length > 1 || row[0] !== "") rows.push(row);
      row = [];
      field = "";
    } else {
      field += ch;
    }
  }
  if (field !== "" || row.length > 0) {
    row.push(field);
    rows.push(row);
  }
  return rows;
}
