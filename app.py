import io
import time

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


def check_row(r) -> str:
    """Flag rows that need a human look."""
    if pd.isna(r["total_amount"]) or not r["invoice_date"]:
        return "Missing data"
    if pd.notna(r["subtotal"]) and pd.notna(r["tax_amount"]):
        if abs(r["subtotal"] + r["tax_amount"] - r["total_amount"]) > 0.05:
            return "Total mismatch"
    return "OK"


api_key = st.secrets.get("GEMINI_API_KEY")
if not api_key:
    st.error("Add GEMINI_API_KEY to .streamlit/secrets.toml")
    st.stop()

files = st.file_uploader(
    "Upload invoices (PDF, JPG, PNG)",
    type=list(MIME.keys()),
    accept_multiple_files=True,
)

if files and st.button("Extract data", type="primary"):
    rows, failed = [], []
    bar = st.progress(0.0)
    for i, f in enumerate(files):
        try:
            ext = f.name.rsplit(".", 1)[-1].lower()
            data = extract_invoice(api_key, f.getvalue(), MIME[ext])
            data["source_file"] = f.name
            rows.append(data)
        except Exception as e:
            failed.append(f"{f.name}: {e}")
        bar.progress((i + 1) / len(files))
        time.sleep(1)  # gentle on free-tier rate limits
    st.session_state["df"] = pd.DataFrame(rows)
    st.session_state["failed"] = failed

for msg in st.session_state.get("failed", []):
    st.warning(f"Could not process {msg}")

df = st.session_state.get("df")
if df is not None and not df.empty:
    df["check"] = df.apply(check_row, axis=1)
    st.subheader("Review and correct")
    st.caption("Click any cell to edit. Rows not marked OK need a look.")
    edited = st.data_editor(df, use_container_width=True, num_rows="dynamic")

    buf = io.BytesIO()
    edited.to_excel(buf, index=False, sheet_name="Invoices")
    st.download_button(
        "Download Excel",
        data=buf.getvalue(),
        file_name="invoices.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )