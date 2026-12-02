import time
from typing import List, Optional

import httpx
from google import genai
from google.genai import errors, types
from pydantic import BaseModel

# Check Google AI Studio for the current free-tier model name if this one errors.
MODEL = "gemini-3.5-flash-lite"

# Automatic retry: temporary failures are retried after these waits (seconds).
RETRY_WAITS = [5, 15, 30]
RETRYABLE_CODES = {429, 500, 502, 503, 504}  # rate limit / server busy

PROMPT = """You are an invoice data extraction system for Indian GST invoices.
Read the attached invoice and return the requested fields.

Rules:
- seller_name / seller_gstin: the company that ISSUED the invoice (top of the invoice).
- buyer_name / buyer_gstin: the company billed ("Buyer / Bill to").
- material_name: the full description of the goods or service on that line.
- invoice_date: return exactly as YYYY-MM-DD. Two-digit years are 20xx (26 = 2026).
- Return one entry in `items` for EVERY product/material line on the invoice.
- Amounts and quantities are plain numbers (no currency symbols, no commas).
- basic_amount is the taxable value of that line before tax.
- cgst, sgst, igst are the tax AMOUNTS in rupees for that line (not percentages).
  If the invoice shows tax only as invoice-level totals, split each tax across
  the lines in proportion to their basic_amount.
- If a field is not on the invoice, return null. Never invent values.
- invoice_value is the final grand total payable (including tax and round-off).
"""


class LineItem(BaseModel):
    material_name: Optional[str] = None
    hsn_code: Optional[str] = None
    quantity: Optional[float] = None
    rate: Optional[float] = None
    basic_amount: Optional[float] = None
    cgst: Optional[float] = None
    sgst: Optional[float] = None
    igst: Optional[float] = None


class Invoice(BaseModel):
    invoice_date: Optional[str] = None
    invoice_number: Optional[str] = None
    seller_name: Optional[str] = None
    seller_gstin: Optional[str] = None
    buyer_name: Optional[str] = None
    buyer_gstin: Optional[str] = None
    items: List[LineItem] = []
    invoice_value: Optional[float] = None


def _call_gemini(client, file_bytes: bytes, mime_type: str) -> dict:
    response = client.models.generate_content(
        model=MODEL,
        contents=[
            types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
            PROMPT,
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=Invoice,
            temperature=0,
        ),
    )
    if response.parsed is None:
        raise ValueError("Empty or invalid response from the AI")
    return response.parsed.model_dump()


def extract_invoice(api_key: str, file_bytes: bytes, mime_type: str) -> dict:
    """Send one invoice (PDF or image) to Gemini and return a dict of fields.

    Temporary problems (rate limit, busy server, network glitch) are retried
    automatically. Permanent problems (bad key, daily limit used up, bad file)
    stop immediately with a clear message.
    """
    client = genai.Client(api_key=api_key)
    last_error = None
    attempts = len(RETRY_WAITS) + 1

    for attempt in range(attempts):
        try:
            return _call_gemini(client, file_bytes, mime_type)
        except errors.APIError as e:
            text = str(e)
            if e.code == 429 and ("perday" in text.lower().replace(" ", "")):
                raise RuntimeError(
                    "Daily free limit reached. Please try again tomorrow."
                ) from e
            if e.code not in RETRYABLE_CODES:
                raise  # permanent: wrong key, bad file, etc.
            last_error = e
        except (httpx.TransportError, ValueError) as e:  # network glitch / bad reply
            last_error = e

        if attempt < attempts - 1:
            time.sleep(RETRY_WAITS[attempt])

    raise RuntimeError(
        f"Failed after {attempts} attempts (server busy or limit reached). "
        f"Please upload this file again in a minute. Details: {last_error}"
    )