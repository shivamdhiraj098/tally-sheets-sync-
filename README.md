# TallyPrime (Supabase) → Live Google Sheets Automation (\$0/Month)

A production-ready, strictly **READ-ONLY** Python data pipeline that automatically syncs multi-company **TallyPrime** accounting data from **Supabase PostgreSQL** into executive, auto-formatted, live-updating **Google Sheets** every **60 seconds** at **\$0/month**.

### Key Highlights
- **Strictly Read-Only & Safe:** Zero TallyPrime / port `9000` connection. Enforces read-only access at both the SQLAlchemy query guard (`ReadOnlyViolationError` blocks every non-`SELECT` statement) and PostgreSQL transaction level (`SET TRANSACTION READ ONLY`), with PgBouncer/Supabase pooler support.
- **Exact TallyPrime Accounting Math:** Fixed-point `Decimal` engine handling Tally Dr/Cr signs, Indian FY (Apr–Mar), bill-wise & FIFO debtor ageing (`0-30d`, `31-60d`, `61-90d`, `90+d`), per-account Cash/Bank/OD running balances, and a tallied Trading, P&L & Balance Sheet (`₹0.00` diff check).
- **Zero-Bloat 8-Tab Architecture:** Builds `Dashboard`, `Debtors (Receivables)`, an interactive `Party Ledger` (powered by native `=FILTER`, `=SUMIF`, `=SCAN` formulas + dropdown validation), `Cash & Bank Book`, `Creditors (Payables)`, `Sales & Purchase`, `P&L & Balance Sheet`, and `All Entries` — plus an optional Master Consolidated workbook.
- **Smart Change Detection & Batching:** Tracks `last_mst_alter_id`, `last_vch_alter_id`, `last_reconcile_at`, and voucher counts to skip unchanged runs with **0** Google Sheets API calls, and updates 20,000+ row workbooks in **<10** batched API calls.
- **Cloud & Local Ready:** Deployable on **Render** (60s `--loop` + `/health` endpoint), **GitHub Actions** (cron), or **Windows Task Scheduler**, backed by **36 automated `pytest` tests**.

---

## Architecture

```text
[TallyPrime] --(existing 5-min sync)--> [Supabase PostgreSQL]
                                                 │
                                    (Strictly READ-ONLY SELECT)
                                                 │
                                                 ▼
                                [tally-supabase-sheets-sync]
                                   • Exact Decimal Tally Math
                                   • Change Detection Checkpoint
                                   • Batched Sheets API (<10 calls/company)
                                                 │
                      ┌──────────────────────────┴──────────────────────────┐
                      ▼                                                     ▼
       [Per-Company Google Sheets]                          [Master Consolidated Sheet]
       8 Executive Tabs per Company                         (Optional — All Companies)
```

---

## Google Sheets Structure (8 Clean Compartments per Company)

Never hits Google Sheets' tab limits — zero tab bloat even with 500+ parties!

| # | Tab Name | What It Shows |
|---|---|---|
| 1 | **`Dashboard`** | Executive KPIs: Company Name, Indian FY (Apr–Mar), Net Sales, Purchases, Gross Profit & Margin, Net Profit & Margin, Cash & Bank Total, Total Receivables, Total Payables, Overdue >90d, Balance Sheet Tally Check, Top 10 Debtors, and **Last Synced At (IST)**. |
| 2 | **`Debtors (Receivables)`** | All Sundry Debtors sorted by highest balance: Opening, Total Billed (`+Dr`), Total Received (`-Cr`), Balance Left to Receive, Ageing (`0-30d`, `31-60d`, `61-90d`, `90+d Overdue`), Status (`PAID` / `PENDING` / `OVERDUE`), Phone, GSTIN. |
| 3 | **`Party Ledger`** | Interactive **dropdown selector** in cell `B3` (every Debtor, Creditor, Bank, Cash, Income & Expense ledger). Powered by native Google Sheets `=FILTER(...)`, `=SUMIF(...)`, and `=SCAN(...)` reading from `All Entries` — displays Opening Balance, Date, Vch No, Type, Items/Qty, Narration, `+ Amount (Dr/In)`, `- Amount (Cr/Out)`, Net Impact, and **live Running Balance**! |
| 4 | **`Cash & Bank Book`** | Top summary of every Cash, Bank, and Bank OD/OCC account + chronological `+Receipt` / `-Payment` register with **live per-account running balance**. |
| 5 | **`Creditors (Payables)`** | All Sundry Creditors: Opening, Total Purchased (`+Cr`), Total Paid (`-Dr`), Balance Left to Pay, and Status (`PAID` / `PENDING`). |
| 6 | **`Sales & Purchase`** | Chronological invoice register: Date, Vch No, Type, Party, **Items & Qty summary** (from `voucher_inventory_entries`, e.g., `10 Trolleys`), Amount, and Narration. |
| 7 | **`P&L & Balance Sheet`** | Side-by-side Trading Account + Profit & Loss statement next to Balance Sheet (Liabilities + Net Profit vs Assets + Closing Stock) with an automated **`TALLIED (₹0.00)`** verification check. |
| 8 | **`All Entries`** | Complete chronological transaction ledger powering the `Party Ledger` dropdown and ad-hoc filtering (handles 20,000+ rows cleanly with automatic batch chunking). |

### Optional Master Consolidated Sheet (3 Tabs)
Set `master_sheet_id` in `sheets_config.yaml` to maintain a group-wide executive view:
1. **`Consolidated Overview`** — Side-by-side KPIs across all companies + `GRAND TOTAL` formulas.
2. **`All Debtors Snapshot`** — All active receivables across companies sorted by highest balance.
3. **`Cash & Bank Consolidated`** — Live balances of every Cash, Bank, and OD account across the group.

### Live +/- Accounting Example (Newbey Tractors)
1. Sale of **10 Trolleys** worth **₹9,00,000** to **Newbey Tractors**, followed by **₹5,00,000** Receipt:
   - `Debtors (Receivables)`: Total Billed `₹9,00,000`, Total Received `₹5,00,000`, Balance Left `₹4,00,000`, Status `PENDING`.
   - `Cash & Bank Book`: `+₹5,00,000` inflow with updated running bank balance.
2. Employee enters the remaining **₹4,00,000** Receipt in Tally (synced to Supabase):
   - `Cash & Bank Book`: Automatically adds `+₹4,00,000` inflow and updates running balance.
   - `Debtors (Receivables)`: Automatically updates Total Received `₹5,00,000 → ₹9,00,000`, Balance Left `₹4,00,000 → ₹0.00`, and flips Status `PENDING → PAID` (green highlight).
   - `Party Ledger`: Selecting `Newbey Tractors` in `B3` shows `+₹9,00,000` (`10 Trolleys`), `-₹5,00,000`, `-₹4,00,000` with live running balance ending at **`₹0.00`**.

---

## Step-by-Step Setup (\$0 Forever)

### Step 1: Create a Free Google Cloud Service Account JSON
Google Sheets API v4 is **100% free** (no billing card required):

1. Open [Google Cloud Console](https://console.cloud.google.com/) and sign in with your Google account.
2. Click the project dropdown (top left) → **New Project** → name it `tally-sheets-sync` → **Create**.
3. Go to **APIs & Services → Library**, search for **Google Sheets API**, click it, and press **Enable**.
4. Go to **IAM & Admin → Service Accounts** → **+ Create Service Account**:
   - Name: `tally-sheets-bot`
   - Click **Create and Continue** → **Done** (no IAM role is needed).
5. Click the newly created service account → open the **Keys** tab → **Add Key → Create new key** → select **JSON** → **Create**.
6. A `.json` file downloads to your computer. Move it into this project folder and rename it to `service_account.json` (already git-ignored).
7. Open `service_account.json` and copy the `"client_email"` value (looks like `tally-sheets-bot@tally-sheets-sync.iam.gserviceaccount.com`).

### Step 2: Create & Share Your Google Sheets
1. Create 1 blank Google Sheet per Tally company (and optionally 1 blank Google Sheet for the Master Consolidated view).
2. In **each** Google Sheet, click **Share** (top right):
   - Paste your service account's `client_email`
   - Set permission to **Editor**
   - Uncheck "Notify people" → click **Share**
3. Copy each spreadsheet's ID from its browser URL:
   ```text
   https://docs.google.com/spreadsheets/d/<COPY_THIS_SHEET_ID>/edit
   ```

### Step 3: Install & Configure Locally
```bash
# 1. Create virtual environment & install packages
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt

# 2. Copy config templates
copy .env.example .env
copy sheets_config.example.yaml sheets_config.yaml
```

Edit **`.env`**:
```env
DATABASE_URL=postgresql://postgres.<PROJECT_REF>:<PASSWORD>@aws-0-ap-south-1.pooler.supabase.com:6543/postgres?pgbouncer=true
GOOGLE_SERVICE_ACCOUNT_FILE=service_account.json
SHEETS_CONFIG_PATH=sheets_config.yaml
STATE_FILE=.sync_state.json
```

Edit **`sheets_config.yaml`** with exact Tally company names from your Supabase `companies` table:
```yaml
master_sheet_id: "YOUR_OPTIONAL_MASTER_SHEET_ID"

companies:
  "Kushal Agro Industries (2026-2027)": "YOUR_COMPANY_1_SHEET_ID"
  "Second Company (2026-2027)": "YOUR_COMPANY_2_SHEET_ID"
```

### Step 4: Run Pre-Flight Verification (`--verify-only`)
Tests strictly read-only Supabase connectivity, lists all companies found in Supabase, and verifies **Editor** write permissions on every Google Sheet **without modifying any sheet data**:

```bash
python sync.py --verify-only
```

### Step 5: Run Your First Sync
```bash
# Single sync run (respects smart change detection)
python sync.py --once

# Force full refresh even if alter IDs haven't changed
python sync.py --once --force

# Sync only one specific company
python sync.py --once --company "Kushal Agro Industries (2026-2027)"

# Continuous local polling mode (default every 300s / 5 minutes)
python sync.py --loop --interval 300
```

---

## Deployment Options (Both \$0/Month)

### Option A: Cloud Automation via GitHub Actions (Recommended — Zero Office PC Needed)
The included workflow [`.github/workflows/sync_sheets.yml`](.github/workflows/sync_sheets.yml) runs automatically **every 10 minutes** in the cloud and caches `.sync_state.json` between runs so unchanged companies do zero writes.

1. Push this project to a **private** GitHub repository (make sure `.env`, `service_account.json`, and `sheets_config.yaml` are NOT committed — `.gitignore` already protects them).
2. In GitHub, open **Settings → Secrets and variables → Actions → New repository secret** and add:
   - `DATABASE_URL`: Your Supabase PostgreSQL Pooler connection string.
   - `GOOGLE_SERVICE_ACCOUNT_JSON`: The entire raw contents of your `service_account.json` (or base64-encoded).
   - `SHEETS_CONFIG_YAML`: The full contents of your `sheets_config.yaml`.
3. Open the **Actions** tab → **Sync Tally Supabase to Google Sheets** → click **Run workflow** to trigger your first cloud sync!

> **Tip on GitHub Actions Free Tier**: Private repositories get 2,000 free Linux minutes/month. At ~15–20 seconds per run every 10 minutes (4,320 runs/mo ≈ 1,100–1,400 min/mo), it stays comfortably within the free tier! If you want even more headroom, adjust the cron to `*/15 * * * *`.

### Option B: Local Windows PC via Windows Task Scheduler
Run the included PowerShell installer from the project root:

```powershell
# Schedule automatic --once sync every 5 minutes (0 idle RAM)
.\scripts\install_windows_task.ps1 -Mode Once -IntervalMinutes 5

# Or run continuous --loop mode at logon
.\scripts\install_windows_task.ps1 -Mode Loop -LoopSeconds 300

# Uninstall later if needed
.\scripts\install_windows_task.ps1 -Uninstall
```

Logs are written to `logs\sync.log`.

---

## Running the Automated Test Suite

```bash
pytest -v
```

Tests verify:
- Supabase Pooler URL normalization (`postgres://` → `postgresql+psycopg://`, stripping `?pgbouncer=true`, enforcing `sslmode=require`, `prepare_threshold=None`)
- Strict READ-ONLY SQL guard blocking `INSERT`/`UPDATE`/`DELETE`/`ALTER`/`DROP`/write CTEs
- Exact TallyPrime Dr/Cr math, invalid voucher exclusion (`is_deleted`/`is_cancelled`/`is_optional`), and Balance Sheet tallying to `₹0.00`
- End-to-end **Newbey Tractors** lifecycle (`₹9L` Sale → `₹5L` Receipt → `₹4L` Receipt → `₹0` `PAID` + live Cash/Bank & Party Ledger running balances)
- Debtors ageing across `0-30d`, `31-60d`, `61-90d`, `90+d Overdue` (both `bill_allocations` and FIFO fallback)
- Smart change detection skipping with **0** Google Sheets API calls when `last_mst_alter_id` and `last_vch_alter_id` are unchanged
- Batched Google Sheets payloads (`<10` API calls/company even for 25,000+ entries), executive styling, `Party Ledger` native formulas & dropdown validation, and non-destructive `--verify-only` checks
