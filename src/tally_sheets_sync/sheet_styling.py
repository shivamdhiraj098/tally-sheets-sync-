"""Google Sheets API v4 executive styling, number formats, validation & conditional rules.

Generates a single consolidated `batchUpdate` request payload per workbook so
styling all 8 tabs takes just ONE Google Sheets API call!
"""

from __future__ import annotations

from typing import Any

from .sheet_payloads import Formula, TabPayload

# Executive color palette (normalized 0.0..1.0 RGB for Google Sheets API v4)
def _hex_rgb(hex_color: str) -> dict[str, float]:
    h = hex_color.lstrip("#")
    return {
        "red": round(int(h[0:2], 16) / 255.0, 4),
        "green": round(int(h[2:4], 16) / 255.0, 4),
        "blue": round(int(h[4:6], 16) / 255.0, 4),
    }


NAVY_HEADER_BG = _hex_rgb("#0F172A")  # Dark navy (#0F172A)
SLATE_SUBHEADER_BG = _hex_rgb("#1E293B")
LIGHT_SLATE_BG = _hex_rgb("#F1F5F9")
SOFT_BLUE_BG = _hex_rgb("#DBEAFE")
BLUE_BORDER = _hex_rgb("#2563EB")
BORDER_GRAY = _hex_rgb("#CBD5E1")
WHITE = _hex_rgb("#FFFFFF")
DARK_TEXT = _hex_rgb("#0F172A")
MUTED_TEXT = _hex_rgb("#475569")

# Conditional formatting palette
GREEN_BG = _hex_rgb("#DCFCE7")
GREEN_FG = _hex_rgb("#166534")
RED_BG = _hex_rgb("#FEE2E2")
RED_FG = _hex_rgb("#991B1B")
AMBER_BG = _hex_rgb("#FEF3C7")
AMBER_FG = _hex_rgb("#92400E")

# Indian Rupee number formats
INR_FORMAT = "₹#,##,##0.00"
INR_SIGNED_FORMAT = "+₹#,##,##0.00;-₹#,##,##0.00;₹0.00"
INR_INFLOW_FORMAT = '+₹#,##,##0.00;;""'
INR_OUTFLOW_FORMAT = '-₹#,##,##0.00;;""'
DATE_FORMAT = "yyyy-mm-dd"
INT_FORMAT = "#,##0"


def _grid_range(sheet_id: int, r1: int, r2: int, c1: int, c2: int) -> dict[str, Any]:
    """Build 0-based [r1, r2) x [c1, c2) GridRange."""
    return {
        "sheetId": sheet_id,
        "startRowIndex": r1,
        "endRowIndex": r2,
        "startColumnIndex": c1,
        "endColumnIndex": c2,
    }


def _repeat_cell(
    sheet_id: int,
    r1: int,
    r2: int,
    c1: int,
    c2: int,
    cell_format: dict[str, Any],
    fields: str,
) -> dict[str, Any]:
    return {
        "repeatCell": {
            "range": _grid_range(sheet_id, r1, r2, c1, c2),
            "cell": {"userEnteredFormat": cell_format},
            "fields": fields,
        }
    }


def _navy_header_req(sheet_id: int, row_0: int, c1: int, c2: int, font_size: int = 10) -> dict[str, Any]:
    return _repeat_cell(
        sheet_id,
        row_0,
        row_0 + 1,
        c1,
        c2,
        {
            "backgroundColor": NAVY_HEADER_BG,
            "textFormat": {
                "foregroundColor": WHITE,
                "bold": True,
                "fontFamily": "Roboto",
                "fontSize": font_size,
            },
            "verticalAlignment": "MIDDLE",
            "wrapStrategy": "WRAP",
        },
        "userEnteredFormat(backgroundColor,textFormat,verticalAlignment,wrapStrategy)",
    )


def _total_row_req(sheet_id: int, row_0: int, c1: int, c2: int) -> list[dict[str, Any]]:
    return [
        _repeat_cell(
            sheet_id,
            row_0,
            row_0 + 1,
            c1,
            c2,
            {
                "backgroundColor": LIGHT_SLATE_BG,
                "textFormat": {
                    "foregroundColor": DARK_TEXT,
                    "bold": True,
                    "fontFamily": "Roboto",
                    "fontSize": 10,
                },
                "verticalAlignment": "MIDDLE",
            },
            "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
        ),
        {
            "updateBorders": {
                "range": _grid_range(sheet_id, row_0, row_0 + 1, c1, c2),
                "top": {"style": "SOLID", "width": 1, "color": NAVY_HEADER_BG},
                "bottom": {"style": "DOUBLE", "width": 1, "color": NAVY_HEADER_BG},
            }
        },
    ]


def _number_format_req(
    sheet_id: int,
    r1: int,
    r2: int,
    c1: int,
    c2: int,
    pattern: str,
    num_type: str = "NUMBER",
    align: str = "RIGHT",
) -> dict[str, Any]:
    return _repeat_cell(
        sheet_id,
        r1,
        r2,
        c1,
        c2,
        {
            "numberFormat": {"type": num_type, "pattern": pattern},
            "horizontalAlignment": align,
        },
        "userEnteredFormat(numberFormat,horizontalAlignment)",
    )


def _borders_req(sheet_id: int, r1: int, r2: int, c1: int, c2: int) -> dict[str, Any]:
    thin = {"style": "SOLID", "width": 1, "color": BORDER_GRAY}
    return {
        "updateBorders": {
            "range": _grid_range(sheet_id, r1, r2, c1, c2),
            "top": thin,
            "bottom": thin,
            "left": thin,
            "right": thin,
            "innerHorizontal": thin,
            "innerVertical": thin,
        }
    }


def _merge_req(sheet_id: int, r1: int, r2: int, c1: int, c2: int) -> dict[str, Any]:
    return {
        "mergeCells": {
            "range": _grid_range(sheet_id, r1, r2, c1, c2),
            "mergeType": "MERGE_ALL",
        }
    }


def _cond_rule_text_eq(
    sheet_id: int,
    r1: int,
    r2: int,
    c1: int,
    c2: int,
    value: str,
    bg: dict[str, float],
    fg: dict[str, float],
    index: int = 0,
) -> dict[str, Any]:
    return {
        "addConditionalFormatRule": {
            "index": index,
            "rule": {
                "ranges": [_grid_range(sheet_id, r1, r2, c1, c2)],
                "booleanRule": {
                    "condition": {
                        "type": "TEXT_EQ",
                        "values": [{"userEnteredValue": value}],
                    },
                    "format": {
                        "backgroundColor": bg,
                        "textFormat": {"foregroundColor": fg, "bold": True},
                    },
                },
            },
        }
    }


def _cond_rule_text_contains(
    sheet_id: int,
    r1: int,
    r2: int,
    c1: int,
    c2: int,
    substring: str,
    bg: dict[str, float],
    fg: dict[str, float],
    index: int = 0,
) -> dict[str, Any]:
    return {
        "addConditionalFormatRule": {
            "index": index,
            "rule": {
                "ranges": [_grid_range(sheet_id, r1, r2, c1, c2)],
                "booleanRule": {
                    "condition": {
                        "type": "TEXT_CONTAINS",
                        "values": [{"userEnteredValue": substring}],
                    },
                    "format": {
                        "backgroundColor": bg,
                        "textFormat": {"foregroundColor": fg, "bold": True},
                    },
                },
            },
        }
    }


def _cond_rule_number(
    sheet_id: int,
    r1: int,
    r2: int,
    c1: int,
    c2: int,
    cond_type: str,  # 'NUMBER_GREATER' | 'NUMBER_LESS'
    threshold: str,
    bg: dict[str, float],
    fg: dict[str, float],
    bold: bool = False,
    index: int = 0,
) -> dict[str, Any]:
    return {
        "addConditionalFormatRule": {
            "index": index,
            "rule": {
                "ranges": [_grid_range(sheet_id, r1, r2, c1, c2)],
                "booleanRule": {
                    "condition": {
                        "type": cond_type,
                        "values": [{"userEnteredValue": threshold}],
                    },
                    "format": {
                        "backgroundColor": bg,
                        "textFormat": {"foregroundColor": fg, "bold": bold},
                    },
                },
            },
        }
    }


def _estimate_column_widths(tab: TabPayload, visible_cols: int) -> list[int]:
    """Compute clean auto-fitted pixel widths from headers and sampled rows."""
    sample_rows = tab.rows[:250]
    widths: list[int] = []
    for col in range(visible_cols):
        max_len = 10
        for r_idx, row in enumerate(sample_rows):
            if col >= len(row):
                continue
            # Ignore merged title banner row (row 0 on report tabs) when computing col 0 width
            if r_idx == 0 and tab.meta.get("kind") in ("dashboard", "party_ledger", "cash_bank", "pnl_bs"):
                continue
            val = row[col]
            if isinstance(val, Formula):
                # Formulas display formatted numbers/status (~16-22 chars), not formula source length
                text_len = 18
            elif isinstance(val, (int, float)):
                text_len = 16
            else:
                text_len = len(str(val or ""))
            if text_len > max_len:
                max_len = text_len
        pixel_width = min(380, max(95, int(max_len * 8.2) + 24))
        widths.append(pixel_width)
    return widths


def _column_width_reqs(sheet_id: int, widths: list[int]) -> list[dict[str, Any]]:
    reqs: list[dict[str, Any]] = []
    for col_idx, px in enumerate(widths):
        reqs.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": col_idx,
                        "endIndex": col_idx + 1,
                    },
                    "properties": {"pixelSize": px},
                    "fields": "pixelSize",
                }
            }
        )
    return reqs


def _set_row_height_req(sheet_id: int, row_0: int, px: int) -> dict[str, Any]:
    return {
        "updateDimensionProperties": {
            "range": {
                "sheetId": sheet_id,
                "dimension": "ROWS",
                "startIndex": row_0,
                "endIndex": row_0 + 1,
            },
            "properties": {"pixelSize": px},
            "fields": "pixelSize",
        }
    }


PROTECTED_RANGE_PREFIX = "Tally Auto-Sync:"
REMARKS_EDITABLE_BG = _hex_rgb("#FFFBEB")  # Subtle soft cream highlight showing editable Remarks column


def _unprotected_ranges_for_tab(sid: int, tab: TabPayload) -> list[dict[str, Any]]:
    """Return 0-based GridRanges that colleagues ARE allowed to edit (ONLY Remarks & Party Ledger!B3)."""
    kind = tab.meta.get("kind", "")
    if kind == "debtors":
        data_end = int(tab.meta.get("data_end_row") or 2)
        return [_grid_range(sid, 1, data_end, 12, 13)]  # Col M: Remarks
    if kind == "bills_receivable":
        gt_row = tab.meta.get("grand_total_row")
        end_row = (int(gt_row) - 1) if gt_row else len(tab.rows)
        if end_row <= 2:
            return []
        return [_grid_range(sid, 2, end_row, 6, 7)]  # Col G: Remarks / Follow-up
    if kind == "party_ledger":
        return [_grid_range(sid, 2, 3, 1, 2)]  # Cell B3: Interactive Party Selector Dropdown ONLY
    if kind == "cash_bank":
        ranges: list[dict[str, Any]] = []
        acct_start = int(tab.meta.get("acct_start_row") or 3)
        acct_end = int(tab.meta.get("acct_end_row") or 3)
        if acct_end >= acct_start:
            ranges.append(_grid_range(sid, acct_start - 1, acct_end, 10, 11))  # Col K: Account Remarks
        reg_start = int(tab.meta.get("register_start_row") or 0)
        reg_end = int(tab.meta.get("register_end_row") or 0)
        if reg_start > 0 and reg_end >= reg_start:
            ranges.append(_grid_range(sid, reg_start - 1, reg_end, 10, 11))  # Col K: Entry Remarks
        return ranges
    if kind == "creditors":
        data_end = int(tab.meta.get("data_end_row") or 2)
        return [_grid_range(sid, 1, data_end, 6, 7)]  # Col G: Remarks
    if kind == "sales_purchase":
        data_end = int(tab.meta.get("data_end_row") or 2)
        return [_grid_range(sid, 1, data_end, 7, 8)]  # Col H: Remarks
    if kind == "all_entries":
        data_end = int(tab.meta.get("data_end_row") or 2)
        return [_grid_range(sid, 1, data_end, 11, 12)]  # Col L: Remarks
    # Dashboard, P&L & Balance Sheet, and Master Consolidated tabs are 100% locked
    return []


def _build_protection_request(
    sid: int,
    tab: TabPayload,
    service_account_email: str | None,
) -> dict[str, Any]:
    """Lock the entire worksheet to Tally Auto-Sync, leaving ONLY Remarks (or Party Ledger!B3) editable."""
    unprotected = _unprotected_ranges_for_tab(sid, tab)
    kind = tab.meta.get("kind", "")
    if kind == "party_ledger":
        desc = f"{PROTECTED_RANGE_PREFIX} Locked (only party dropdown B3 is editable)"
    elif unprotected:
        desc = f"{PROTECTED_RANGE_PREFIX} Locked to Tally data (only Remarks column is editable)"
    else:
        desc = f"{PROTECTED_RANGE_PREFIX} Locked read-only (auto-updated from Tally)"

    protected_range: dict[str, Any] = {
        "range": {"sheetId": sid},
        "description": desc,
        "warningOnly": False,
        "editors": {
            "users": [service_account_email] if service_account_email else [],
            "domainUsersCanEdit": False,
        },
    }
    if unprotected:
        protected_range["unprotectedRanges"] = unprotected
    return {"addProtectedRange": {"protectedRange": protected_range}}


def _build_bills_receivable_filled_locks(
    sid: int,
    tab: TabPayload,
    service_account_email: str | None,
) -> list[dict[str, Any]]:
    """Lock ONLY the filled Tally cells/columns on `Bills Receivable` (A1:F<end_row> and header G1:G2).

    Leaves Col G (`G3:...` Remarks / Follow-up), all empty columns to the right (`H:J`+),
    and all empty rows below the Grand Total completely UNLOCKED for editors!
    """
    end_row = max(len(tab.rows), 2)
    editors_obj = {
        "users": [service_account_email] if service_account_email else [],
        "domainUsersCanEdit": False,
    }
    return [
        {
            "addProtectedRange": {
                "protectedRange": {
                    "range": _grid_range(sid, 0, end_row, 0, 6),  # A1:F<end_row> (all filled Tally columns)
                    "description": f"{PROTECTED_RANGE_PREFIX} Bills Receivable filled Tally data (A1:F{end_row})",
                    "warningOnly": False,
                    "editors": editors_obj,
                }
            }
        },
        {
            "addProtectedRange": {
                "protectedRange": {
                    "range": _grid_range(sid, 0, 2, 6, 7),  # G1:G2 (banner & Remarks header only)
                    "description": f"{PROTECTED_RANGE_PREFIX} Bills Receivable Remarks header (G1:G2)",
                    "warningOnly": False,
                    "editors": editors_obj,
                }
            }
        },
    ]


def build_formatting_requests(
    tabs: list[TabPayload],
    sheet_id_by_title: dict[str, int],
    existing_cond_rule_counts: dict[str, int] | None = None,
    existing_merges: dict[str, list[dict[str, Any]]] | None = None,
    existing_protected_range_ids: dict[str, list[int]] | None = None,
    service_account_email: str | None = None,
    lock_tally_cells: bool = False,
    lock_bills_receivable_filled: bool = True,
) -> list[dict[str, Any]]:
    """Build all Google Sheets API v4 styling, validation, width, protection & conditional requests."""
    requests: list[dict[str, Any]] = []
    cond_counts = existing_cond_rule_counts or {}
    merges_map = existing_merges or {}
    prot_map = existing_protected_range_ids or {}

    for tab in tabs:
        sid = sheet_id_by_title[tab.title]
        kind = tab.meta.get("kind", "")

        # 1. Remove stale conditional formatting rules, merges & Tally Auto-Sync protections
        old_rule_count = cond_counts.get(tab.title, 0)
        for _ in range(old_rule_count):
            requests.append({"deleteConditionalFormatRule": {"sheetId": sid, "index": 0}})

        for old_merge in merges_map.get(tab.title, []):
            requests.append({"unmergeCells": {"range": old_merge}})

        for old_pr_id in prot_map.get(tab.title, []):
            requests.append({"deleteProtectedRange": {"protectedRangeId": old_pr_id}})

        # 2. Freeze header row & set clean default font across active grid
        requests.append(
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sid,
                        "gridProperties": {"frozenRowCount": tab.frozen_rows},
                    },
                    "fields": "gridProperties.frozenRowCount",
                }
            }
        )
        visible_cols = 9 if kind == "party_ledger" else tab.col_count
        default_font_rows = (
            tab.meta["grid_rows_needed"] if kind == "party_ledger" else max(len(tab.rows), 1)
        )
        requests.append(
            _repeat_cell(
                sid,
                0,
                default_font_rows,
                0,
                visible_cols,
                {
                    "textFormat": {
                        "fontFamily": "Roboto",
                        "fontSize": 10,
                        "foregroundColor": DARK_TEXT,
                    },
                    "verticalAlignment": "MIDDLE",
                },
                "userEnteredFormat(textFormat,verticalAlignment)",
            )
        )

        # 3. Tab-specific executive styling
        if kind == "dashboard":
            _style_dashboard(requests, sid, tab)
        elif kind == "debtors":
            _style_debtors(requests, sid, tab)
        elif kind == "bills_receivable":
            _style_bills_receivable(requests, sid, tab)
        elif kind == "party_ledger":
            _style_party_ledger(requests, sid, tab)
        elif kind == "cash_bank":
            _style_cash_bank(requests, sid, tab)
        elif kind == "creditors":
            _style_creditors(requests, sid, tab)
        elif kind == "sales_purchase":
            _style_sales_purchase(requests, sid, tab)
        elif kind == "pnl_bs":
            _style_pnl_bs(requests, sid, tab)
        elif kind == "all_entries":
            _style_all_entries(requests, sid, tab)
        elif kind == "master_overview":
            _style_master_overview(requests, sid, tab)
        elif kind == "master_debtors":
            _style_master_debtors(requests, sid, tab)
        elif kind == "master_cash_bank":
            _style_master_cash_bank(requests, sid, tab)

        # 4. Lock ONLY the filled Tally columns on `Bills Receivable` (A1:F + G1:G2 header),
        #    leaving Col G remarks, empty columns H..J+, empty bottom rows, and all other 8 tabs UNLOCKED!
        if lock_tally_cells:
            requests.append(_build_protection_request(sid, tab, service_account_email))
        elif lock_bills_receivable_filled and kind == "bills_receivable":
            requests.extend(
                _build_bills_receivable_filled_locks(sid, tab, service_account_email)
            )

    return requests


def _style_dashboard(reqs: list[dict[str, Any]], sid: int, tab: TabPayload) -> None:
    top_start = tab.meta["top_debtors_start_row"]  # 1-based
    top_end = tab.meta["top_debtors_end_row"]

    # Row 1: Hero navy title banner (merged A1:F1)
    reqs.append(_merge_req(sid, 0, 1, 0, 6))
    reqs.append(_navy_header_req(sid, 0, 0, 6, font_size=13))
    reqs.append(_set_row_height_req(sid, 0, 38))

    # Row 2: Metadata bar
    reqs.append(
        _repeat_cell(
            sid,
            1,
            2,
            0,
            6,
            {
                "backgroundColor": LIGHT_SLATE_BG,
                "textFormat": {"fontSize": 9, "foregroundColor": MUTED_TEXT, "italic": True},
            },
            "userEnteredFormat(backgroundColor,textFormat)",
        )
    )

    # Row 4: KPI Section Headers
    reqs.append(_navy_header_req(sid, 3, 0, 6, font_size=10))
    reqs.append(_set_row_height_req(sid, 3, 28))

    # Rows 5-10: KPI labels bold + INR formatting on amounts
    reqs.append(
        _repeat_cell(
            sid, 4, 10, 0, 1, {"textFormat": {"bold": True}}, "userEnteredFormat.textFormat.bold"
        )
    )
    reqs.append(
        _repeat_cell(
            sid, 4, 10, 3, 4, {"textFormat": {"bold": True}}, "userEnteredFormat.textFormat.bold"
        )
    )
    # Left numeric KPIs: B6:B10 (0-based rows 5..10, col 1)
    reqs.append(_number_format_req(sid, 5, 10, 1, 2, INR_FORMAT))
    reqs.append(
        _repeat_cell(
            sid, 4, 10, 1, 2, {"textFormat": {"bold": True, "fontSize": 11}}, "userEnteredFormat.textFormat(bold,fontSize)"
        )
    )
    # Right numeric KPIs: E5:E9 (0-based rows 4..9, col 4)
    reqs.append(_number_format_req(sid, 4, 9, 4, 5, INR_FORMAT))
    reqs.append(
        _repeat_cell(
            sid, 4, 10, 4, 5, {"textFormat": {"bold": True, "fontSize": 11}}, "userEnteredFormat.textFormat(bold,fontSize)"
        )
    )
    reqs.append(_borders_req(sid, 3, 10, 0, 6))

    # Conditional highlights on KPIs (Profit/Cash positive green, negative red; Overdue > 0 red; TALLIED green)
    reqs.append(_cond_rule_number(sid, 7, 10, 1, 2, "NUMBER_GREATER", "0", GREEN_BG, GREEN_FG, bold=True))
    reqs.append(_cond_rule_number(sid, 7, 10, 1, 2, "NUMBER_LESS", "0", RED_BG, RED_FG, bold=True))
    reqs.append(_cond_rule_number(sid, 6, 7, 4, 5, "NUMBER_GREATER", "0", RED_BG, RED_FG, bold=True))
    reqs.append(_cond_rule_text_eq(sid, 8, 9, 5, 6, "TALLIED", GREEN_BG, GREEN_FG))
    reqs.append(_cond_rule_text_eq(sid, 8, 9, 5, 6, "CHECK DIFF", RED_BG, RED_FG))

    # Row 12: Top 10 Debtors Banner
    reqs.append(_merge_req(sid, 11, 12, 0, 6))
    reqs.append(
        _repeat_cell(
            sid,
            11,
            12,
            0,
            6,
            {
                "backgroundColor": SLATE_SUBHEADER_BG,
                "textFormat": {"foregroundColor": WHITE, "bold": True, "fontSize": 10},
            },
            "userEnteredFormat(backgroundColor,textFormat)",
        )
    )
    # Row 13: Top 10 table header
    reqs.append(_navy_header_req(sid, 12, 0, 6))
    reqs.append(_number_format_req(sid, top_start - 1, top_end, 1, 5, INR_FORMAT))
    reqs.append(_borders_req(sid, 12, top_end, 0, 6))

    # Status conditional colors for Top 10 Debtors
    reqs.append(_cond_rule_text_eq(sid, top_start - 1, top_end, 5, 6, "PAID", GREEN_BG, GREEN_FG))
    reqs.append(_cond_rule_text_eq(sid, top_start - 1, top_end, 5, 6, "PENDING", AMBER_BG, AMBER_FG))
    reqs.append(_cond_rule_text_eq(sid, top_start - 1, top_end, 5, 6, "OVERDUE", RED_BG, RED_FG))

    reqs.extend(_column_width_reqs(sid, [240, 165, 220, 225, 175, 230]))


def _style_debtors(reqs: list[dict[str, Any]], sid: int, tab: TabPayload) -> None:
    end_row = len(tab.rows)
    data_end = tab.meta["data_end_row"]
    total_row = tab.meta["total_row"]

    reqs.append(_navy_header_req(sid, 0, 0, 13))
    reqs.append(_set_row_height_req(sid, 0, 30))
    reqs.append(_number_format_req(sid, 1, end_row, 1, 9, INR_FORMAT))
    reqs.append(_borders_req(sid, 0, end_row, 0, 13))
    # Soft cream fill on editable Remarks column M (col 12)
    reqs.append(
        _repeat_cell(
            sid,
            1,
            data_end,
            12,
            13,
            {"backgroundColor": REMARKS_EDITABLE_BG},
            "userEnteredFormat.backgroundColor",
        )
    )

    if total_row:
        reqs.extend(_total_row_req(sid, total_row - 1, 0, 13))

    # Conditional formatting: Status column J (col 9) & Overdue 90+d column I (col 8)
    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 9, 10, "PAID", GREEN_BG, GREEN_FG))
    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 9, 10, "PENDING", AMBER_BG, AMBER_FG))
    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 9, 10, "OVERDUE", RED_BG, RED_FG))
    reqs.append(_cond_rule_number(sid, 1, data_end, 8, 9, "NUMBER_GREATER", "0", RED_BG, RED_FG, bold=True))

    widths = _estimate_column_widths(tab, 13)
    widths[0] = max(widths[0], 230)
    widths[12] = max(widths[12], 210)
    reqs.extend(_column_width_reqs(sid, widths))


def _style_bills_receivable(reqs: list[dict[str, Any]], sid: int, tab: TabPayload) -> None:
    end_row = len(tab.rows)
    party_rows: list[int] = tab.meta["party_header_rows"]
    subtotal_rows: list[int] = tab.meta["subtotal_rows"]
    grand_total_row: int | None = tab.meta["grand_total_row"]

    # Row 1: Dark navy banner (merged A1:G1)
    reqs.append(_merge_req(sid, 0, 1, 0, 7))
    reqs.append(_navy_header_req(sid, 0, 0, 7, font_size=12))
    reqs.append(_set_row_height_req(sid, 0, 34))

    # Row 2: Dark navy column headers (frozen with Row 1)
    reqs.append(_navy_header_req(sid, 1, 0, 7, font_size=10))
    reqs.append(_set_row_height_req(sid, 1, 28))

    # Column number/date formats across rows 3..end_row
    reqs.append(_number_format_req(sid, 2, end_row, 0, 1, DATE_FORMAT, num_type="DATE", align="CENTER"))
    reqs.append(_number_format_req(sid, 2, end_row, 3, 4, INR_FORMAT))
    reqs.append(_number_format_req(sid, 2, end_row, 4, 5, DATE_FORMAT, num_type="DATE", align="CENTER"))
    reqs.append(_number_format_req(sid, 2, end_row, 5, 6, INT_FORMAT, align="CENTER"))
    reqs.append(_borders_req(sid, 1, end_row, 0, 7))

    # Soft cream fill on editable Remarks column G (col 6) on bill rows
    data_end = (grand_total_row - 1) if grand_total_row else end_row
    if data_end > 2:
        reqs.append(
            _repeat_cell(
                sid,
                2,
                data_end,
                6,
                7,
                {"backgroundColor": REMARKS_EDITABLE_BG},
                "userEnteredFormat.backgroundColor",
            )
        )

    # Highlight each Party header row cleanly (soft blue/slate bold on A..F, cream on editable G)
    for pr in party_rows:
        reqs.append(
            _repeat_cell(
                sid,
                pr - 1,
                pr,
                0,
                6,
                {
                    "backgroundColor": SOFT_BLUE_BG,
                    "textFormat": {"bold": True, "foregroundColor": DARK_TEXT, "fontSize": 10},
                },
                "userEnteredFormat(backgroundColor,textFormat)",
            )
        )
        reqs.append(
            _repeat_cell(
                sid,
                pr - 1,
                pr,
                6,
                7,
                {"textFormat": {"bold": True, "foregroundColor": DARK_TEXT, "fontSize": 10}},
                "userEnteredFormat.textFormat",
            )
        )

    # Highlight each Party subtotal row cleanly
    for sr in subtotal_rows:
        reqs.append(
            _repeat_cell(
                sid,
                sr - 1,
                sr,
                0,
                7,
                {
                    "backgroundColor": LIGHT_SLATE_BG,
                    "textFormat": {"bold": True, "foregroundColor": DARK_TEXT, "fontSize": 10},
                },
                "userEnteredFormat(backgroundColor,textFormat)",
            )
        )

    if grand_total_row:
        reqs.extend(_total_row_req(sid, grand_total_row - 1, 0, 7))

    # Overdue by days (Col F, 0-based col 5): >90 red, 31-90 amber, 0-30 green (never colors blank header/subtotal cells)
    data_end = (grand_total_row - 1) if grand_total_row else end_row
    reqs.append(_cond_rule_number(sid, 2, data_end, 5, 6, "NUMBER_GREATER", "90", RED_BG, RED_FG, bold=True, index=0))
    reqs.append(_cond_rule_number(sid, 2, data_end, 5, 6, "NUMBER_GREATER", "30", AMBER_BG, AMBER_FG, bold=True, index=1))
    reqs.append(
        {
            "addConditionalFormatRule": {
                "index": 2,
                "rule": {
                    "ranges": [_grid_range(sid, 2, data_end, 5, 6)],
                    "booleanRule": {
                        "condition": {
                            "type": "NUMBER_BETWEEN",
                            "values": [{"userEnteredValue": "0"}, {"userEnteredValue": "30"}],
                        },
                        "format": {
                            "backgroundColor": GREEN_BG,
                            "textFormat": {"foregroundColor": GREEN_FG, "bold": False},
                        },
                    },
                },
            }
        }
    )

    reqs.extend(_column_width_reqs(sid, [110, 145, 290, 155, 110, 125, 200]))


def _style_party_ledger(reqs: list[dict[str, Any]], sid: int, tab: TabPayload) -> None:
    lookup_last_row = tab.meta["lookup_last_row"]
    grid_rows = tab.meta["grid_rows_needed"]

    # Row 1: Title banner A1:I1
    reqs.append(_merge_req(sid, 0, 1, 0, 9))
    reqs.append(_navy_header_req(sid, 0, 0, 9, font_size=12))
    reqs.append(_set_row_height_req(sid, 0, 34))

    # Row 2: Instruction tip
    reqs.append(_merge_req(sid, 1, 2, 0, 9))
    reqs.append(
        _repeat_cell(
            sid,
            1,
            2,
            0,
            9,
            {"textFormat": {"italic": True, "fontSize": 9, "foregroundColor": MUTED_TEXT}},
            "userEnteredFormat.textFormat",
        )
    )

    # Row 3 & Row 4: Party selector and live KPI summary bar
    reqs.append(
        _repeat_cell(
            sid,
            2,
            4,
            0,
            9,
            {"backgroundColor": LIGHT_SLATE_BG, "textFormat": {"bold": True}},
            "userEnteredFormat(backgroundColor,textFormat.bold)",
        )
    )
    # Highlight dropdown cell B3 with crisp blue accent
    reqs.append(
        _repeat_cell(
            sid,
            2,
            3,
            1,
            2,
            {
                "backgroundColor": SOFT_BLUE_BG,
                "textFormat": {"bold": True, "fontSize": 11, "foregroundColor": DARK_TEXT},
            },
            "userEnteredFormat(backgroundColor,textFormat)",
        )
    )
    reqs.append(
        {
            "updateBorders": {
                "range": _grid_range(sid, 2, 3, 1, 2),
                "top": {"style": "SOLID_MEDIUM", "width": 2, "color": BLUE_BORDER},
                "bottom": {"style": "SOLID_MEDIUM", "width": 2, "color": BLUE_BORDER},
                "left": {"style": "SOLID_MEDIUM", "width": 2, "color": BLUE_BORDER},
                "right": {"style": "SOLID_MEDIUM", "width": 2, "color": BLUE_BORDER},
            }
        }
    )

    # Data validation dropdown on B3 pointing to hidden lookup column M2:M<lookup_last_row>
    reqs.append(
        {
            "setDataValidation": {
                "range": _grid_range(sid, 2, 3, 1, 2),
                "rule": {
                    "condition": {
                        "type": "ONE_OF_RANGE",
                        "values": [{"userEnteredValue": f"='Party Ledger'!$M$2:$M${lookup_last_row}"}],
                    },
                    "showCustomUi": True,
                    "strict": False,
                },
            }
        }
    )

    # Summary numbers on Row 4: B4, D4, F4, H4
    reqs.append(_number_format_req(sid, 3, 4, 1, 2, INR_FORMAT))
    reqs.append(_number_format_req(sid, 3, 4, 3, 4, INR_FORMAT))
    reqs.append(_number_format_req(sid, 3, 4, 5, 6, INR_FORMAT))
    reqs.append(_number_format_req(sid, 3, 4, 7, 8, INR_FORMAT))
    reqs.append(_number_format_req(sid, 2, 3, 7, 8, INT_FORMAT))
    reqs.append(_borders_req(sid, 2, 4, 0, 9))

    # Row 6: Transaction Table Header
    reqs.append(_navy_header_req(sid, 5, 0, 9))
    reqs.append(_set_row_height_req(sid, 5, 28))

    # Dynamic statement formatting across rows 7..grid_rows
    reqs.append(_number_format_req(sid, 6, grid_rows, 0, 1, DATE_FORMAT, num_type="DATE", align="CENTER"))
    reqs.append(_number_format_req(sid, 6, grid_rows, 5, 6, INR_INFLOW_FORMAT))
    reqs.append(_number_format_req(sid, 6, grid_rows, 6, 7, INR_OUTFLOW_FORMAT))
    reqs.append(_number_format_req(sid, 6, grid_rows, 7, 8, INR_SIGNED_FORMAT))
    reqs.append(_number_format_req(sid, 6, grid_rows, 8, 9, INR_FORMAT))

    # Conditional colors: I4 status + transaction +Dr / -Cr impacts
    reqs.append(_cond_rule_text_eq(sid, 3, 4, 8, 9, "PAID", GREEN_BG, GREEN_FG))
    reqs.append(_cond_rule_text_contains(sid, 3, 4, 8, 9, "PENDING", AMBER_BG, AMBER_FG))
    reqs.append(_cond_rule_text_contains(sid, 3, 4, 8, 9, "PAYABLE", RED_BG, RED_FG))
    reqs.append(_cond_rule_number(sid, 6, grid_rows, 7, 8, "NUMBER_GREATER", "0", GREEN_BG, GREEN_FG))
    reqs.append(_cond_rule_number(sid, 6, grid_rows, 7, 8, "NUMBER_LESS", "0", RED_BG, RED_FG))

    # Hide helper lookup columns M..P (cols 12..16)
    reqs.append(
        {
            "updateDimensionProperties": {
                "range": {
                    "sheetId": sid,
                    "dimension": "COLUMNS",
                    "startIndex": 12,
                    "endIndex": 16,
                },
                "properties": {"hiddenByUser": True},
                "fields": "hiddenByUser",
            }
        }
    )

    reqs.extend(_column_width_reqs(sid, [120, 120, 105, 220, 240, 145, 145, 145, 155]))


def _style_cash_bank(reqs: list[dict[str, Any]], sid: int, tab: TabPayload) -> None:
    acct_start = tab.meta["acct_start_row"]
    acct_end = tab.meta["acct_end_row"]
    acct_total = tab.meta["acct_total_row"]
    reg_banner = tab.meta["register_banner_row"]
    reg_header = tab.meta["register_header_row"]
    reg_start = tab.meta["register_start_row"]
    reg_end = tab.meta["register_end_row"]

    # Row 1: Hero title
    reqs.append(_merge_req(sid, 0, 1, 0, 11))
    reqs.append(_navy_header_req(sid, 0, 0, 11, font_size=12))
    reqs.append(_set_row_height_req(sid, 0, 34))

    # Row 2: Account summary header
    reqs.append(_navy_header_req(sid, 1, 0, 11))
    reqs.append(_number_format_req(sid, acct_start - 1, acct_total or acct_end, 2, 6, INR_FORMAT))
    reqs.append(_borders_req(sid, 1, acct_total or acct_end, 0, 11))
    reqs.append(
        _repeat_cell(
            sid,
            acct_start - 1,
            acct_end,
            10,
            11,
            {"backgroundColor": REMARKS_EDITABLE_BG},
            "userEnteredFormat.backgroundColor",
        )
    )
    if acct_total:
        reqs.extend(_total_row_req(sid, acct_total - 1, 0, 11))

    # Summary conditional highlights
    reqs.append(_cond_rule_text_eq(sid, acct_start - 1, acct_end, 6, 7, "AVAILABLE", GREEN_BG, GREEN_FG))
    reqs.append(_cond_rule_text_eq(sid, acct_start - 1, acct_end, 6, 7, "OVERDRAWN", RED_BG, RED_FG))
    reqs.append(_cond_rule_number(sid, acct_start - 1, acct_end, 5, 6, "NUMBER_LESS", "0", RED_BG, RED_FG, bold=True))

    # Register banner & header
    reqs.append(_merge_req(sid, reg_banner - 1, reg_banner, 0, 11))
    reqs.append(
        _repeat_cell(
            sid,
            reg_banner - 1,
            reg_banner,
            0,
            11,
            {
                "backgroundColor": SLATE_SUBHEADER_BG,
                "textFormat": {"foregroundColor": WHITE, "bold": True, "fontSize": 10},
            },
            "userEnteredFormat(backgroundColor,textFormat)",
        )
    )
    reqs.append(_navy_header_req(sid, reg_header - 1, 0, 11))
    reqs.append(_set_row_height_req(sid, reg_header - 1, 28))

    # Register number formats & borders
    reqs.append(_number_format_req(sid, reg_start - 1, reg_end, 0, 1, DATE_FORMAT, num_type="DATE", align="CENTER"))
    reqs.append(_number_format_req(sid, reg_start - 1, reg_end, 5, 6, INR_INFLOW_FORMAT))
    reqs.append(_number_format_req(sid, reg_start - 1, reg_end, 6, 7, INR_OUTFLOW_FORMAT))
    reqs.append(_number_format_req(sid, reg_start - 1, reg_end, 7, 8, INR_SIGNED_FORMAT))
    reqs.append(_number_format_req(sid, reg_start - 1, reg_end, 8, 9, INR_FORMAT))
    reqs.append(_borders_req(sid, reg_header - 1, reg_end, 0, 11))
    reqs.append(
        _repeat_cell(
            sid,
            reg_start - 1,
            reg_end,
            10,
            11,
            {"backgroundColor": REMARKS_EDITABLE_BG},
            "userEnteredFormat.backgroundColor",
        )
    )

    # Green for +inflows, soft red for -outflows / negative running balance
    reqs.append(_cond_rule_number(sid, reg_start - 1, reg_end, 7, 8, "NUMBER_GREATER", "0", GREEN_BG, GREEN_FG, bold=True))
    reqs.append(_cond_rule_number(sid, reg_start - 1, reg_end, 7, 8, "NUMBER_LESS", "0", RED_BG, RED_FG, bold=True))
    reqs.append(_cond_rule_number(sid, reg_start - 1, reg_end, 8, 9, "NUMBER_LESS", "0", RED_BG, RED_FG, bold=True))

    reqs.extend(_column_width_reqs(sid, [110, 115, 100, 180, 210, 140, 140, 140, 165, 240, 200]))


def _style_creditors(reqs: list[dict[str, Any]], sid: int, tab: TabPayload) -> None:
    end_row = len(tab.rows)
    data_end = tab.meta["data_end_row"]
    total_row = tab.meta["total_row"]

    reqs.append(_navy_header_req(sid, 0, 0, 7))
    reqs.append(_set_row_height_req(sid, 0, 30))
    reqs.append(_number_format_req(sid, 1, end_row, 1, 5, INR_FORMAT))
    reqs.append(_borders_req(sid, 0, end_row, 0, 7))
    reqs.append(
        _repeat_cell(
            sid,
            1,
            data_end,
            6,
            7,
            {"backgroundColor": REMARKS_EDITABLE_BG},
            "userEnteredFormat.backgroundColor",
        )
    )

    if total_row:
        reqs.extend(_total_row_req(sid, total_row - 1, 0, 7))

    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 5, 6, "PAID", GREEN_BG, GREEN_FG))
    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 5, 6, "PENDING", AMBER_BG, AMBER_FG))

    widths = _estimate_column_widths(tab, 7)
    widths[0] = max(widths[0], 240)
    widths[6] = max(widths[6], 210)
    reqs.extend(_column_width_reqs(sid, widths))


def _style_sales_purchase(reqs: list[dict[str, Any]], sid: int, tab: TabPayload) -> None:
    end_row = len(tab.rows)
    total_row = tab.meta["total_row"]
    data_end = tab.meta["data_end_row"]

    reqs.append(_navy_header_req(sid, 0, 0, 8))
    reqs.append(_set_row_height_req(sid, 0, 30))
    reqs.append(_number_format_req(sid, 1, end_row, 0, 1, DATE_FORMAT, num_type="DATE", align="CENTER"))
    reqs.append(_number_format_req(sid, 1, end_row, 5, 6, INR_FORMAT))
    reqs.append(_borders_req(sid, 0, end_row, 0, 8))
    reqs.append(
        _repeat_cell(
            sid,
            1,
            data_end,
            7,
            8,
            {"backgroundColor": REMARKS_EDITABLE_BG},
            "userEnteredFormat.backgroundColor",
        )
    )

    if total_row:
        reqs.extend(_total_row_req(sid, total_row - 1, 0, 8))

    # Subtle green tag on Sales, amber on Purchase, red on Credit/Debit Note
    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 2, 3, "Sales", GREEN_BG, GREEN_FG))
    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 2, 3, "Purchase", SOFT_BLUE_BG, DARK_TEXT))
    reqs.append(_cond_rule_text_contains(sid, 1, data_end, 2, 3, "Note", RED_BG, RED_FG))

    reqs.extend(_column_width_reqs(sid, [110, 125, 110, 220, 260, 150, 240, 200]))


def _style_pnl_bs(reqs: list[dict[str, Any]], sid: int, tab: TabPayload) -> None:
    end_row = len(tab.rows)
    bs_total = tab.meta["bs_total_row"]
    bs_check = tab.meta["bs_check_row"]
    left_total = tab.meta["left_total_row"]

    # Row 1: Title banner
    reqs.append(_merge_req(sid, 0, 1, 0, 9))
    reqs.append(_navy_header_req(sid, 0, 0, 9, font_size=12))
    reqs.append(_set_row_height_req(sid, 0, 34))

    # Row 2: Dual section headers
    reqs.append(_merge_req(sid, 1, 2, 0, 4))
    reqs.append(_merge_req(sid, 1, 2, 5, 9))
    reqs.append(
        _repeat_cell(
            sid,
            1,
            2,
            0,
            4,
            {
                "backgroundColor": SLATE_SUBHEADER_BG,
                "textFormat": {"foregroundColor": WHITE, "bold": True, "fontSize": 10},
            },
            "userEnteredFormat(backgroundColor,textFormat)",
        )
    )
    reqs.append(
        _repeat_cell(
            sid,
            1,
            2,
            5,
            9,
            {
                "backgroundColor": SLATE_SUBHEADER_BG,
                "textFormat": {"foregroundColor": WHITE, "bold": True, "fontSize": 10},
            },
            "userEnteredFormat(backgroundColor,textFormat)",
        )
    )

    # Row 3: Column headers
    reqs.append(_navy_header_req(sid, 2, 0, 4))
    reqs.append(_navy_header_req(sid, 2, 5, 9))

    # Number formats for Dr/Cr & Liabilities/Assets columns
    reqs.append(_number_format_req(sid, 3, end_row, 1, 3, INR_FORMAT))
    reqs.append(_number_format_req(sid, 3, end_row, 6, 7, INR_FORMAT))
    reqs.append(_number_format_req(sid, 3, end_row, 8, 9, INR_FORMAT))

    # Left subsections & highlights
    for r in tab.meta["left_subsection_rows"]:
        reqs.append(
            _repeat_cell(
                sid,
                r - 1,
                r,
                0,
                4,
                {
                    "backgroundColor": LIGHT_SLATE_BG,
                    "textFormat": {"bold": True, "foregroundColor": DARK_TEXT},
                },
                "userEnteredFormat(backgroundColor,textFormat)",
            )
        )
    for r in tab.meta["left_highlight_rows"]:
        reqs.extend(_total_row_req(sid, r - 1, 0, 4))
    if left_total:
        reqs.extend(_total_row_req(sid, left_total - 1, 0, 4))
        reqs.append(_cond_rule_number(sid, left_total - 1, left_total, 2, 3, "NUMBER_GREATER", "0", GREEN_BG, GREEN_FG, bold=True))
        reqs.append(_cond_rule_number(sid, left_total - 1, left_total, 2, 3, "NUMBER_LESS", "0", RED_BG, RED_FG, bold=True))

    # Right totals & Tallied check
    reqs.extend(_total_row_req(sid, bs_total - 1, 5, 9))
    reqs.append(
        _repeat_cell(
            sid,
            bs_check - 1,
            bs_check,
            5,
            9,
            {"textFormat": {"bold": True}},
            "userEnteredFormat.textFormat.bold",
        )
    )
    reqs.append(_cond_rule_text_contains(sid, bs_check - 1, bs_check, 6, 7, "TALLIED", GREEN_BG, GREEN_FG))
    reqs.append(_cond_rule_text_contains(sid, bs_check - 1, bs_check, 6, 7, "DIFF", RED_BG, RED_FG))

    # Borders for both blocks
    reqs.append(_borders_req(sid, 2, end_row, 0, 4))
    reqs.append(_borders_req(sid, 2, bs_check, 5, 9))

    reqs.extend(_column_width_reqs(sid, [230, 145, 145, 115, 28, 230, 145, 230, 145]))


def _style_all_entries(reqs: list[dict[str, Any]], sid: int, tab: TabPayload) -> None:
    end_row = max(2, len(tab.rows))

    reqs.append(_navy_header_req(sid, 0, 0, 12))
    reqs.append(_set_row_height_req(sid, 0, 30))

    # Fast column-wide number formatting (handles 20,000+ rows in just 5 API objects!)
    reqs.append(_number_format_req(sid, 1, end_row, 0, 1, DATE_FORMAT, num_type="DATE", align="CENTER"))
    reqs.append(_number_format_req(sid, 1, end_row, 6, 7, INR_SIGNED_FORMAT))
    reqs.append(_number_format_req(sid, 1, end_row, 7, 9, INR_FORMAT))
    reqs.append(
        _repeat_cell(
            sid,
            1,
            end_row,
            11,
            12,
            {"backgroundColor": REMARKS_EDITABLE_BG},
            "userEnteredFormat.backgroundColor",
        )
    )

    # Enable native filter on header row for effortless ad-hoc exploration
    reqs.append(
        {
            "setBasicFilter": {
                "filter": {"range": _grid_range(sid, 0, end_row, 0, 12)}
            }
        }
    )

    reqs.extend(_column_width_reqs(sid, [105, 115, 100, 195, 205, 155, 145, 135, 135, 220, 240, 200]))


def _style_master_overview(reqs: list[dict[str, Any]], sid: int, tab: TabPayload) -> None:
    end_row = len(tab.rows)
    data_end = tab.meta["data_end_row"]
    total_row = tab.meta["total_row"]

    reqs.append(_navy_header_req(sid, 0, 0, 13))
    reqs.append(_set_row_height_req(sid, 0, 32))
    reqs.append(_number_format_req(sid, 1, end_row, 2, 10, INR_FORMAT))
    reqs.append(_borders_req(sid, 0, end_row, 0, 13))
    if total_row:
        reqs.extend(_total_row_req(sid, total_row - 1, 0, 13))

    reqs.append(_cond_rule_number(sid, 1, data_end, 5, 6, "NUMBER_GREATER", "0", GREEN_BG, GREEN_FG, bold=True))
    reqs.append(_cond_rule_number(sid, 1, data_end, 5, 6, "NUMBER_LESS", "0", RED_BG, RED_FG, bold=True))
    reqs.append(_cond_rule_number(sid, 1, data_end, 9, 10, "NUMBER_GREATER", "0", RED_BG, RED_FG, bold=True))
    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 10, 11, "TALLIED", GREEN_BG, GREEN_FG))
    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 10, 11, "CHECK DIFF", RED_BG, RED_FG))

    reqs.extend(_column_width_reqs(sid, [250, 115, 145, 145, 145, 150, 150, 150, 145, 140, 110, 185, 185]))


def _style_master_debtors(reqs: list[dict[str, Any]], sid: int, tab: TabPayload) -> None:
    end_row = len(tab.rows)
    data_end = tab.meta["data_end_row"]
    total_row = tab.meta["total_row"]

    reqs.append(_navy_header_req(sid, 0, 0, 12))
    reqs.append(_set_row_height_req(sid, 0, 30))
    reqs.append(_number_format_req(sid, 1, end_row, 2, 9, INR_FORMAT))
    reqs.append(_borders_req(sid, 0, end_row, 0, 12))
    if total_row:
        reqs.extend(_total_row_req(sid, total_row - 1, 0, 12))

    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 9, 10, "PAID", GREEN_BG, GREEN_FG))
    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 9, 10, "PENDING", AMBER_BG, AMBER_FG))
    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 9, 10, "OVERDUE", RED_BG, RED_FG))
    reqs.append(_cond_rule_number(sid, 1, data_end, 8, 9, "NUMBER_GREATER", "0", RED_BG, RED_FG, bold=True))

    reqs.extend(_column_width_reqs(sid, [230, 220, 145, 145, 155, 120, 120, 120, 130, 105, 130, 155]))


def _style_master_cash_bank(reqs: list[dict[str, Any]], sid: int, tab: TabPayload) -> None:
    end_row = len(tab.rows)
    data_end = tab.meta["data_end_row"]
    total_row = tab.meta["total_row"]

    reqs.append(_navy_header_req(sid, 0, 0, 8))
    reqs.append(_set_row_height_req(sid, 0, 30))
    reqs.append(_number_format_req(sid, 1, end_row, 3, 7, INR_FORMAT))
    reqs.append(_borders_req(sid, 0, end_row, 0, 8))
    if total_row:
        reqs.extend(_total_row_req(sid, total_row - 1, 0, 8))

    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 7, 8, "AVAILABLE", GREEN_BG, GREEN_FG))
    reqs.append(_cond_rule_text_eq(sid, 1, data_end, 7, 8, "OVERDRAWN", RED_BG, RED_FG))
    reqs.append(_cond_rule_number(sid, 1, data_end, 6, 7, "NUMBER_LESS", "0", RED_BG, RED_FG, bold=True))

    reqs.extend(_column_width_reqs(sid, [230, 200, 145, 145, 145, 145, 155, 115]))
