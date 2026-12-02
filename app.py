import io
import time
from datetime import datetime

import pandas as pd
import streamlit as st

from extractor import extract_invoice

st.set_page_config(page_title="Invoice Extractor", layout="wide")
st.title("Invoice Extractor")

MIME = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
}

# The Excel file contains exactly these columns, in this order.
EXCEL_COLS = [
    "S.No",
    "Date",
    "Invoice No.",
    "Party Name",
    "GST No.",
    "Material Name",
    "Material HSN",
    "Material Quantity",
    "Rate",
    "Basic Amount",
    "CGST",
    "SGST",
    "IGST",
    "Gross Amount (Invoice Value)",
]


def fmt_date(s):
    """YYYY-MM-DD -> DD-MM-YYYY (falls back to the raw text)."""
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%d-%m-%Y")
    except (TypeError, ValueError):
        return s


def num(x):
    return x if isinstance(x, (int, float)) else 0.0


def check_invoice(inv: dict) -> str:
    """Flag invoices a human should double-check."""
    items = inv.get("items") or []
    if not (inv.get("invoice_number") and inv.get("invoice_date")
            and inv.get("invoice_value") and items):
        return "Missing data"
    calc = sum(
        num(i.get("basic_amount")) + num(i.get("cgst"))
        + num(i.get("sgst")) + num(i.get("igst"))
        for i in items
    )
    if abs(calc - inv["invoice_value"]) > 1.5:  # Rs 1.5 round-off allowance
        return "Total mismatch"
    return "OK"


def pick_party(inv: dict, mode: str, client_gstin: str):
    """Decide the party (and whether it is a Purchase or Sales invoice).

    If the client's GSTIN is given, it is matched against the invoice:
      client is the buyer  -> Purchase (party = seller)
      client is the seller -> Sales    (party = buyer)
    Otherwise the screen choice (mode) is used.
    """
    client = (client_gstin or "").strip().upper()
    seller = (inv.get("seller_gstin") or "").strip().upper()
    buyer = (inv.get("buyer_gstin") or "").strip().upper()
    if client and buyer == client:
        vtype = "Purchase"
    elif client and seller == client:
        vtype = "Sales"
    else:
        vtype = mode
    if vtype == "Purchase":
        return inv.get("seller_name"), inv.get("seller_gstin"), vtype
    return inv.get("buyer_name"), inv.get("buyer_gstin"), vtype


def flatten(inv: dict, first_sno: int, source: str, mode: str, client_gstin: str) -> list:
    """One invoice -> one row per material line.

    Invoice details repeat on every row. Gross Amount appears only on the
    FIRST row of each invoice so summing the column never double counts.
    """
    status = check_invoice(inv)
    party_name, party_gst, vtype = pick_party(inv, mode, client_gstin)
    items = inv.get("items") or [{}]
    ref = f"{inv.get('invoice_number')}|{party_name}"
    rows = []
    for idx, it in enumerate(items):
        rows.append({
            "S.No": first_sno + idx,
            "Date": fmt_date(inv.get("invoice_date")),
            "Invoice No.": inv.get("invoice_number"),
            "Party Name": party_name,
            "GST No.": party_gst,
            "Material Name": it.get("material_name"),
            "Material HSN": it.get("hsn_code"),
            "Material Quantity": it.get("quantity"),
            "Rate": it.get("rate"),
            "Basic Amount": it.get("basic_amount"),
            "CGST": it.get("cgst"),
            "SGST": it.get("sgst"),
            "IGST": it.get("igst"),
            "Gross Amount (Invoice Value)": inv.get("invoice_value") if idx == 0 else None,
            # screen-only helpers (never written to Excel)
            "Type": vtype,
            "Check": status,
            "Source File": source,
            "_ref": ref,
        })
    return rows


def to_excel(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Invoices")
        ws = writer.sheets["Invoices"]
        ws.freeze_panes = "A2"
        for col in ws.columns:
            width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(width + 3, 45)
    return buf.getvalue()


api_key = st.secrets.get("GEMINI_API_KEY")
if not api_key:
    st.error("Add GEMINI_API_KEY to .streamlit/secrets.toml")
    st.stop()

mode = st.radio(
    "These invoices are",
    ["Purchase (party = seller)", "Sales (party = buyer)"],
    horizontal=True,
)
mode_key = "Purchase" if mode.startswith("Purchase") else "Sales"
client_gstin = st.text_input(
    "Client GSTIN (optional)",
    help="If you enter the GSTIN of the business whose books you are writing, "
    "the app detects Purchase or Sales for every invoice automatically.",
)

files = st.file_uploader(
    "Upload invoices (PDF, JPG, PNG)",
    type=list(MIME.keys()),
    accept_multiple_files=True,
)

if files and st.button("Extract data", type="primary"):
    all_rows, failed = [], []
    bar = st.progress(0.0)
    for i, f in enumerate(files):
        try:
            ext = f.name.rsplit(".", 1)[-1].lower()
            inv = extract_invoice(api_key, f.getvalue(), MIME[ext])
            all_rows.extend(flatten(inv, len(all_rows) + 1, f.name, mode_key, client_gstin))
        except Exception as e:
            failed.append(f"{f.name}: {e}")
        bar.progress((i + 1) / len(files))
        time.sleep(4)  # keeps us under 15 requests per minute

    new_df = pd.DataFrame(all_rows)
    if not new_df.empty:
        # same invoice uploaded twice (from different files)
        dup = new_df.groupby("_ref")["Source File"].transform("nunique") > 1
        new_df.loc[dup, "Check"] = "Duplicate invoice"
        new_df = new_df.drop(columns="_ref")
    st.session_state["df"] = new_df
    st.session_state["failed"] = failed

for msg in st.session_state.get("failed", []):
    st.warning(f"Could not process {msg}")

df = st.session_state.get("df")
if df is not None and not df.empty:
    st.subheader("Review and correct")
    st.caption(
        "Click any cell to edit. Invoices not marked OK need a look. "
        "'Type', 'Check' and 'Source File' are for review only and are not in the Excel file."
    )
    edited = st.data_editor(df, use_container_width=True, num_rows="dynamic")

    st.download_button(
        "Download Excel",
        data=to_excel(edited[EXCEL_COLS]),
        file_name="invoices.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )