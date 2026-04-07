"""
matching_engines.py — Core matching/export logic for ZPL App integration.
Extracted from standalone Tkinter apps. No GUI dependencies.
"""
import csv
import os
import re
import io
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd
from openpyxl.styles import Font, PatternFill

# ═══ Constants ═══
MASTER_COLUMN_CANDIDATES = ["Trade No.", "TradeNo", "Trade No", "Trade Number", "Trade #"]
TRADEBOOK_COLUMN_CANDIDATES = ["TradeNo", "XTS Order No", "Trade No", "Trade Number", "Trade #"]
DATE_COLUMN_CANDIDATES = ["Date", "Trade Date", "Execution Date", "Time"]
SUPPORTED_EXTENSIONS = {".xlsx", ".xls", ".xlsm", ".csv"}


# ═══ Utility functions ═══

def normalize_name(value: str) -> str:
    return "".join(ch.lower() for ch in value if ch.isalnum())

def find_column(df: pd.DataFrame, candidates: List[str]) -> Optional[str]:
    column_map = {normalize_name(col): col for col in df.columns}
    for candidate in candidates:
        normalized = normalize_name(candidate)
        if normalized in column_map:
            return column_map[normalized]
    return None

def find_column_in_list(columns: List[str], candidates: List[str]) -> Optional[str]:
    column_map = {normalize_name(col): col for col in columns}
    for candidate in candidates:
        normalized = normalize_name(candidate)
        if normalized in column_map:
            return column_map[normalized]
    return None

def read_spreadsheet(path_or_stream, filename=None) -> pd.DataFrame:
    if isinstance(path_or_stream, (str, Path)):
        path = Path(path_or_stream)
        suffix = path.suffix.lower()
        if suffix in {".xlsx", ".xlsm"}:
            df = pd.read_excel(path, engine="openpyxl", dtype=str)
        elif suffix == ".xls":
            try:
                df = pd.read_excel(path, engine="xlrd", dtype=str)
            except Exception:
                df = pd.read_csv(path, dtype=str)
        else:
            df = pd.read_csv(path, dtype=str)
    else:
        # File-like object from upload
        fname = (filename or '').lower()
        if fname.endswith(('.xlsx', '.xlsm')):
            df = pd.read_excel(path_or_stream, engine="openpyxl", dtype=str)
        elif fname.endswith('.xls'):
            df = pd.read_excel(path_or_stream, engine="xlrd", dtype=str)
        else:
            df = pd.read_csv(path_or_stream, dtype=str)

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [' '.join(str(c) for c in col if str(c).strip() and str(c) != 'nan').strip() or f'Col_{i}' for i, col in enumerate(df.columns)]
    df.columns = [str(col).strip() for col in df.columns]
    df = df.loc[:, ~df.columns.duplicated()]
    return df

def read_columns(path_or_stream, filename=None) -> List[str]:
    if isinstance(path_or_stream, (str, Path)):
        path = Path(path_or_stream)
        suffix = path.suffix.lower()
        if suffix in {".xlsx", ".xlsm"}:
            cols = pd.read_excel(path, engine="openpyxl", nrows=0).columns
        elif suffix == ".xls":
            cols = pd.read_excel(path, engine="xlrd", nrows=0).columns
        else:
            cols = pd.read_csv(path, nrows=0).columns
    else:
        fname = (filename or '').lower()
        if fname.endswith(('.xlsx', '.xlsm')):
            cols = pd.read_excel(path_or_stream, engine="openpyxl", nrows=0).columns
        elif fname.endswith('.xls'):
            cols = pd.read_excel(path_or_stream, engine="xlrd", nrows=0).columns
        else:
            cols = pd.read_csv(path_or_stream, nrows=0).columns
    return [str(c).strip() for c in cols]


# ═══ Trade Matching ═══

def match_trades(master_stream, master_filename, master_col,
                 tradebook_streams, tradebook_filenames, tradebook_cols):
    """Match master trades against tradebook files. Returns Excel bytes."""
    master_df = read_spreadsheet(master_stream, master_filename)
    if master_col not in master_df.columns:
        raise ValueError(f"Column '{master_col}' not found in master file.")

    master_df = master_df.copy()
    master_df["TradeNoNorm"] = master_df[master_col].astype(str).str.strip().replace({"nan": ""})

    tradebook_frames = []
    original_tradebooks = {}
    for stream, fname, tcol in zip(tradebook_streams, tradebook_filenames, tradebook_cols):
        df = read_spreadsheet(stream, fname)
        if tcol not in df.columns:
            raise ValueError(f"Column '{tcol}' not found in {fname}")
        original_tradebooks[fname] = df.copy()
        df = df.copy()
        df["TradebookRow"] = df.index + 1
        df["TradeNoNorm"] = df[tcol].astype(str).str.strip().replace({"nan": ""})
        df["TradebookFile"] = fname
        tradebook_frames.append(df)

    if not tradebook_frames:
        raise ValueError("No tradebook data loaded.")

    tradebook_df = pd.concat(tradebook_frames, ignore_index=True)
    master_norm_set = set(v for v in master_df["TradeNoNorm"] if v != "")
    tradebook_norm_set = set(v for v in tradebook_df["TradeNoNorm"] if v != "")

    master_df["Match"] = ""
    has_value = master_df["TradeNoNorm"].ne("")
    master_df.loc[has_value, "Match"] = master_df.loc[has_value, "TradeNoNorm"].isin(tradebook_norm_set).map(lambda v: "Yes" if v else "No")

    file_map = {}
    for _, row in tradebook_df.iterrows():
        key = row["TradeNoNorm"]
        if key == "":
            continue
        file_map.setdefault(key, []).append(str(row["TradebookFile"]))

    master_df["Match Tab Name"] = master_df["TradeNoNorm"].map(lambda k: ", ".join(dict.fromkeys(file_map.get(k, [])))).where(has_value, "")
    master_output = master_df.drop(columns=["TradeNoNorm"])

    # Reorder columns
    first = [c for c in ["Match", "Match Tab Name"] if c in master_output.columns]
    rest = [c for c in master_output.columns if c not in first]
    master_output = master_output[first + rest]

    # Build Excel
    buf = io.BytesIO()
    matched_fill = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
    matched_font = Font(color="006100")
    unmatched_fill = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
    unmatched_font = Font(color="9C0006")

    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        master_output.to_excel(writer, index=False, sheet_name="Master")
        for fname, odf in original_tradebooks.items():
            sheet = fname[:31].replace('/', '_')
            odf.to_excel(writer, index=False, sheet_name=sheet)
        # Color code master sheet
        ws = writer.book["Master"]
        headers = [cell.value for cell in ws[1]]
        if "Match" in headers:
            mi = headers.index("Match") + 1
            for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
                val = row[mi - 1].value
                if isinstance(val, str) and val.strip():
                    fills = (matched_fill, matched_font) if val.strip().lower() == "yes" else (unmatched_fill, unmatched_font)
                    for cell in row:
                        cell.fill = fills[0]
                        cell.font = fills[1]

    buf.seek(0)
    matched = int(master_output["Match"].eq("Yes").sum()) if "Match" in master_output.columns else 0
    unmatched = int(master_output["Match"].eq("No").sum()) if "Match" in master_output.columns else 0
    return buf, {"matched": matched, "unmatched": unmatched, "total": len(master_output)}


# ═══ Folder Merge ═══

def merge_folder(folder_path):
    """Merge all spreadsheets in a folder into one Excel file. Returns Excel bytes."""
    folder = Path(folder_path)
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS)
    if not files:
        raise ValueError("No supported files found in folder.")

    frames = []
    master_columns = None
    for i, path in enumerate(files):
        df = read_spreadsheet(path)
        if df.empty:
            continue
        df["Source File"] = path.name
        if i == 0:
            frames.append(df)
            master_columns = list(df.columns)
        else:
            if master_columns:
                df = df.reindex(columns=master_columns)
            frames.append(df)

    if not frames:
        raise ValueError("No data found in any file.")

    merged = pd.concat(frames, ignore_index=True, copy=False)
    date_col = find_column_in_list(master_columns or [], DATE_COLUMN_CANDIDATES)
    if date_col and date_col in merged.columns:
        merged["_sort"] = pd.to_datetime(merged[date_col], errors="coerce", dayfirst=True)
        merged = merged.sort_values("_sort").drop(columns=["_sort"])

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        merged.to_excel(writer, index=False, sheet_name="Merged")
    buf.seek(0)
    return buf, {"files": len(files), "rows": len(merged)}


# ═══ HTML Table Exporter ═══

class TableHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = []
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._current_table = []
        self._current_row = []
        self._current_cell = ""

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "table":
            self._in_table = True
            self._current_table = []
        elif tag == "tr" and self._in_table:
            self._in_row = True
            self._current_row = []
        elif tag in ("td", "th") and self._in_row:
            self._in_cell = True
            self._current_cell = ""

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("td", "th") and self._in_cell:
            self._in_cell = False
            self._current_row.append(self._current_cell.strip())
        elif tag == "tr" and self._in_row:
            self._in_row = False
            if self._current_row:
                self._current_table.append(self._current_row)
        elif tag == "table" and self._in_table:
            self._in_table = False
            if self._current_table:
                self.tables.append(self._current_table)

    def handle_data(self, data):
        if self._in_cell:
            self._current_cell += data

def parse_html_tables(html_content):
    parser = TableHTMLParser()
    parser.feed(html_content)
    return parser.tables

def _parse_number(value):
    if not value:
        return 0.0
    if not isinstance(value, str):
        value = str(value)
    normalized = value.replace(",", "").replace("(", "-").replace(")", "").strip()
    try:
        return float(normalized)
    except ValueError:
        return 0.0

def _normalize_text(value):
    if not value:
        return ""
    import re
    return re.sub(r"[^a-z]", "", value.lower())

def _has_pay_keywords(header_row):
    if not header_row:
        return False
    text = " ".join(cell for cell in header_row if cell).lower()
    return any(kw in text for kw in ("payin", "pay in", "payout", "pay out"))

def _find_col_index(header_row, keywords):
    for idx, cell in enumerate(header_row):
        if not cell:
            continue
        norm = _normalize_text(cell)
        if any(kw in norm for kw in [_normalize_text(k) for k in keywords]):
            return idx
    return None

def _build_trade_summary(header, rows):
    """Build buy/sell summary per symbol from trade table rows."""
    if not header or not rows:
        return None, []
    sym_idx = _find_col_index(header, ("securitycontractdescription", "securitycontract", "symbol", "description", "script"))
    side_idx = _find_col_index(header, ("buy", "sell", "buysell", "side"))
    qty_idx = _find_col_index(header, ("quantity", "qty", "tradedqty"))
    price_idx = _find_col_index(header, ("grossrate", "tradepriceperunit", "netrate", "priceperunit", "rate", "price"))
    if sym_idx is None or side_idx is None or qty_idx is None:
        return None, []

    summary = {}
    for row in rows:
        symbol = (row[sym_idx] if sym_idx < len(row) else '').strip() or 'Unknown'
        side = _normalize_text(row[side_idx] if side_idx < len(row) else '')
        qty = _parse_number(row[qty_idx] if qty_idx < len(row) else '0')
        price = _parse_number(row[price_idx] if price_idx and price_idx < len(row) else '0')

        rec = summary.setdefault(symbol, {"bq": 0, "sq": 0, "bv": 0, "sv": 0})
        if "buy" in side:
            rec["bq"] += qty
            rec["bv"] += price * qty
        elif "sell" in side:
            rec["sq"] += qty
            rec["sv"] += price * qty

    out = []
    for sym, r in summary.items():
        bavg = r["bv"] / r["bq"] if r["bq"] else 0
        savg = r["sv"] / r["sq"] if r["sq"] else 0
        net = round(r["sq"] - r["bq"], 2)
        mtm = round((savg - bavg) * r["sq"], 2)
        turnover = round(r["bq"] * bavg + r["sq"] * savg, 2)
        out.append([sym, round(r["bq"], 2), round(r["sq"], 2),
                     round(bavg, 2) if r["bq"] else "", round(savg, 2) if r["sq"] else "",
                     net, mtm, turnover])
    return ["Symbol", "BuyQty", "SellQty", "AvgBuy", "AvgSell", "NetQty", "MTM", "Turnover"], out


def export_html_tables(html_content):
    """Parse HTML tables, build trade summaries, return Excel bytes."""
    tables = parse_html_tables(html_content)
    if not tables:
        raise ValueError("No tables found in the HTML content.")

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        # Sheet 1: All raw tables
        for i, table in enumerate(tables):
            if len(table) < 2:
                continue
            headers = table[0]
            rows = table[1:]
            df = pd.DataFrame(rows, columns=headers)
            sheet = f"Table_{i+1}"
            df.to_excel(writer, index=False, sheet_name=sheet[:31])

        # Sheet: Trade Summary (buy/sell analysis)
        for i, table in enumerate(tables):
            if len(table) < 2:
                continue
            header = table[0]
            rows = table[1:]
            summary_header, summary_rows = _build_trade_summary(header, rows)
            if summary_rows:
                df_sum = pd.DataFrame(summary_rows, columns=summary_header)
                df_sum.to_excel(writer, index=False, sheet_name="Trade_Summary")
                # Color code NetQty
                ws = writer.book["Trade_Summary"]
                hdrs = [c.value for c in ws[1]]
                if "NetQty" in hdrs:
                    ni = hdrs.index("NetQty") + 1
                    green = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
                    red = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
                    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
                        val = _parse_number(str(row[ni-1].value or '0'))
                        fill = green if abs(val) < 0.01 else red
                        for cell in row:
                            cell.fill = fill
                break  # Only first trade table

        # Sheet: Payout Analysis (if pay keywords found)
        for i, table in enumerate(tables):
            if len(table) < 2:
                continue
            header = table[0]
            if not _has_pay_keywords(header):
                continue
            rows = table[1:]
            total_idx = _find_col_index(header, ("total",))
            payin_idx = _find_col_index(header, ("payin", "pay in"))
            payout_idx = _find_col_index(header, ("payout", "pay out"))
            if total_idx is not None:
                enriched_header = header + ["Payin-Total", "Payout-Total"]
                enriched_rows = []
                for row in rows:
                    total = _parse_number(row[total_idx] if total_idx < len(row) else '0')
                    payin = _parse_number(row[payin_idx] if payin_idx and payin_idx < len(row) else '0')
                    payout = _parse_number(row[payout_idx] if payout_idx and payout_idx < len(row) else '0')
                    enriched_rows.append(row + [round(payin - total, 2), round(payout - total, 2)])
                df_pay = pd.DataFrame(enriched_rows, columns=enriched_header)
                df_pay.to_excel(writer, index=False, sheet_name="Payout_Analysis")
                break

    buf.seek(0)
    trade_summary_count = 0
    for table in tables:
        if len(table) >= 2:
            h, r = _build_trade_summary(table[0], table[1:])
            if r:
                trade_summary_count = len(r)
                break
    return buf, {"tables": len(tables), "trade_symbols": trade_summary_count}


# ═══ Contract Note Processor (from Zenith V2.2.4) ═══

import math
import chardet as _chardet

def _safe_float(x):
    try:
        v = float(x)
        return 0.0 if math.isnan(v) else v
    except Exception:
        return 0.0

def _is_nan(val):
    if val is None:
        return True
    s = str(val).strip()
    return s == "" or s.lower() == "nan" or s.lower() == "none"

def _normalize_col_name(name):
    import re
    return re.sub(r"[^a-z0-9]", "", str(name).lower())

def _find_col(df, candidates):
    norm = {_normalize_col_name(c): c for c in df.columns}
    for cand in candidates:
        k = _normalize_col_name(cand)
        if k in norm:
            return norm[k]
    return None

def _read_tabular(stream, filename):
    """Read CSV or Excel from upload stream."""
    fname = (filename or '').lower()
    if fname.endswith(('.xlsx', '.xlsm')):
        return pd.read_excel(stream, dtype=object, engine="openpyxl")
    elif fname.endswith('.xls'):
        try:
            return pd.read_excel(stream, dtype=object, engine="xlrd")
        except Exception:
            stream.seek(0)
            raw = stream.read()
            enc = _chardet.detect(raw).get('encoding', 'utf-8')
            return pd.read_csv(io.BytesIO(raw), sep=None, engine="python", dtype=object, encoding=enc)
    else:
        raw = stream.read()
        enc = _chardet.detect(raw).get('encoding', 'utf-8')
        return pd.read_csv(io.BytesIO(raw), sep=None, engine="python", dtype=object, encoding=enc)


def contract_note_summary(streams, filenames, mode='convex', export_format='xlsx'):
    """
    Process contract note files and build trade summary.
    mode: 'convex' (Parasram Convex), 'xts' (Parasram XTS), 'thincred' (XTS Thincred), 'z1' (Greeksoft - ParasRam)
    Returns file bytes + stats dict.
    """
    all_rows = []

    # Column candidates per mode
    if mode == 'convex':
        symbol_candidates = ["Instrument", "Symbol", "Script", "Scrip", "ScripName"]
        qty_candidates = ["Qty", "Quantity", "TradedQty"]
        rate_candidates = ["Rate", "Price", "AvgPrice", "TradePrice"]
        side_candidates = ["BuySell", "Side", "B/S", "OrderSide", "TransType"]
    elif mode == 'xts':
        symbol_candidates = ["Symbol", "Script", "Scrip", "ScripName", "Instrument"]
        qty_candidates = ["Qty", "Quantity", "TradedQty", "FilledQty"]
        rate_candidates = ["Rate", "Price", "AvgPrice", "TradePrice", "ExecutionPrice"]
        side_candidates = ["Side", "BuySell", "B/S", "OrderSide"]
    elif mode == 'thincred':
        symbol_candidates = ["TradingSymbol", "Symbol", "Script", "Instrument"]
        qty_candidates = ["Quantity", "Qty", "TradedQty", "FilledQty"]
        rate_candidates = ["LastTradedPrice", "Price", "Rate", "AvgPrice"]
        side_candidates = ["OrderSide", "Side", "BuySell"]
    elif mode == 'greeksoft':
        symbol_candidates = ["ScripName", "Script", "Symbol", "Instrument", "SecurityContractDescription"]
        qty_candidates = ["Qty", "Quantity", "TradedQty", "FilledQty", "TradeQty"]
        rate_candidates = ["Rate", "Price", "AvgPrice", "GrossRate", "TradePricePerUnit", "NetRate"]
        side_candidates = ["BuySell", "Side", "B/S", "OrderSide", "Buy/Sell"]
    elif mode == 'z1':
        # Aligned with parasram_converter_updated.py load_z1_summary().
        symbol_candidates = ["Scrip", "Script", "Trading Symbol", "Symbol"]
        qty_candidates = ["Qty", "Quantity"]
        rate_candidates = ["Price", "Average Price", "AvgPrice"]
        side_candidates = ["B_S", "Side", "Buy/Sell"]
    else:  # summary (auto-detect)
        symbol_candidates = ["Symbol", "Script", "Scrip", "ScripName", "Instrument", "SecurityContractDescription", "TradingSymbol"]
        qty_candidates = ["Qty", "Quantity", "TradedQty", "FilledQty", "TradeQty"]
        rate_candidates = ["Rate", "Price", "AvgPrice", "GrossRate", "LastTradedPrice", "NetRate", "TradePricePerUnit"]
        side_candidates = ["BuySell", "Side", "B/S", "OrderSide", "Buy/Sell", "TransType"]

    for stream, fname in zip(streams, filenames):
        df = _read_tabular(stream, fname)
        sym_col = _find_col(df, symbol_candidates)
        qty_col = _find_col(df, qty_candidates)
        rate_col = _find_col(df, rate_candidates)
        side_col = _find_col(df, side_candidates)

        if not sym_col:
            continue

        for _, row in df.iterrows():
            symbol = str(row.get(sym_col, '')).strip()
            if not symbol or symbol.lower() in ('nan', 'none', ''):
                continue

            qty = _safe_float(row.get(qty_col, 0)) if qty_col else 0
            rate = _safe_float(row.get(rate_col, 0)) if rate_col else 0

            side = str(row.get(side_col, '')).strip().upper() if side_col else ''
            is_buy = side in ('B', 'BUY', 'B/S:B')
            is_sell = side in ('S', 'SELL', 'B/S:S')

            all_rows.append({
                'File': fname,
                'Symbol': symbol,
                'Side': 'Buy' if is_buy else 'Sell' if is_sell else side,
                'Qty': qty,
                'Rate': rate,
                'Value': qty * rate,
            })

    if not all_rows:
        raise ValueError("No trade data found in uploaded files.")

    # Build summary by symbol
    summary = {}
    for r in all_rows:
        key = r['Symbol']
        if key not in summary:
            summary[key] = {'Symbol': key, 'BuyQty': 0, 'BuyValue': 0, 'SellQty': 0, 'SellValue': 0}
        if r['Side'] == 'Buy':
            summary[key]['BuyQty'] += r['Qty']
            summary[key]['BuyValue'] += r['Value']
        elif r['Side'] == 'Sell':
            summary[key]['SellQty'] += r['Qty']
            summary[key]['SellValue'] += r['Value']

    rows_out = []
    for s in summary.values():
        bavg = (s['BuyValue'] / s['BuyQty']) if s['BuyQty'] else 0
        savg = (s['SellValue'] / s['SellQty']) if s['SellQty'] else 0
        net_qty = round(s['SellQty'] - s['BuyQty'], 2)
        rows_out.append({
            'Symbol': s['Symbol'],
            'BuyQty': round(s['BuyQty'], 2),
            'BuyAvgRate': round(bavg, 2),
            'SellQty': round(s['SellQty'], 2),
            'SellAvgRate': round(savg, 2),
            'NetQty': net_qty,
        })

    df_summary = pd.DataFrame(rows_out)
    df_detail = pd.DataFrame(all_rows)

    export_format = (export_format or 'xlsx').strip().lower()
    if export_format == 'csv':
        csv_buf = io.StringIO()
        df_summary.to_csv(csv_buf, index=False)
        out_buf = io.BytesIO(csv_buf.getvalue().encode('utf-8'))
        out_buf.seek(0)
    else:
        out_buf = io.BytesIO()
        with pd.ExcelWriter(out_buf, engine="openpyxl") as writer:
            df_summary.to_excel(writer, index=False, sheet_name="Summary")
            df_detail.to_excel(writer, index=False, sheet_name="All_Trades")

            # Color code NetQty
            ws = writer.book["Summary"]
            headers = [c.value for c in ws[1]]
            if "NetQty" in headers:
                ni = headers.index("NetQty") + 1
                green = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
                red = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
                for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
                    val = _safe_float(row[ni-1].value)
                    if abs(val) < 0.01:
                        for cell in row:
                            cell.fill = green
                    else:
                        for cell in row:
                            cell.fill = red
        out_buf.seek(0)
    return out_buf, {
        "symbols": len(rows_out),
        "trades": len(all_rows),
        "files": len(filenames),
        "open_positions": sum(1 for r in rows_out if abs(r['NetQty']) > 0.01),
    }
