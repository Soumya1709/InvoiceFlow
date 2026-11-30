from typing import Optional

from google import genai
from google.genai import types
from pydantic import BaseModel

# Check Google AI Studio for the current free-tier model name if this one errors.
MODEL = "gemini-2.5-flash"

PROMPT = """You are an invoice data extraction system.
Read the attached invoice and return the requested fields.
Rules:
- invoice_date must be in YYYY-MM-DD format.
- Amounts must be plain numbers (no currency symbols or thousand separators).
- If a field is not present on the invoice, return null. Never guess.
- total_amount is the final amount payable, including tax.
"""


class Invoice(BaseModel):
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    vendor_name: Optional[str] = None
    vendor_tax_id: Optional[str] = None  # GSTIN / VAT number
    currency: Optional[str] = None
    subtotal: Optional[float] = None
    tax_amount: Optional[float] = None
    total_amount: Optional[float] = None


def extract_invoice(api_key: str, file_bytes: bytes, mime_type: str) -> dict:
    """Send one invoice (PDF or image) to Gemini and return a dict of fields."""
    client = genai.Client(api_key=api_key)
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
    return response.parsed.model_dump()