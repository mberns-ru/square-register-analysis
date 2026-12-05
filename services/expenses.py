"""Expense book: storage, allocation to days, and drafting from plain-language descriptions."""

from __future__ import annotations

import base64
import json
import re
from datetime import date

import pandas as pd

from utils.constants import EXPENSE_CATEGORIES, FREQUENCIES

COLUMNS = ["Category", "Description", "Vendor", "Amount", "Frequency", "Start Date", "End Date", "Status", "Receipt"]


def empty_book() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype="object") for c in COLUMNS}).astype({"Amount": float})


def sample_book(start: date) -> pd.DataFrame:
    """Placeholder figures for a small cafe so the profit views have something to show.
    Every row is marked Estimated; replace them with real numbers."""
    rows = [
        ("Rent", "Storefront lease", "Landlord", 3000.0, "Monthly"),
        ("Payroll", "Staff wages", "", 1700.0, "Weekly"),
        ("Utilities / Bills", "Electric, gas, water, internet", "", 650.0, "Monthly"),
        ("Ingredients", "Coffee, dairy, bakery, produce", "", 1400.0, "Weekly"),
        ("Supplies", "Cups, lids, napkins, cleaning", "", 300.0, "Monthly"),
        ("Insurance", "General liability", "", 2400.0, "Yearly"),
    ]
    df = pd.DataFrame(rows, columns=["Category", "Description", "Vendor", "Amount", "Frequency"])
    df["Start Date"] = start
    df["End Date"] = None
    df["Status"] = "Estimated"
    df["Receipt"] = None
    return df[COLUMNS]


def normalize_book(df: pd.DataFrame | None) -> pd.DataFrame:
    """The expense book with exactly COLUMNS, in order (missing Status -> Estimated, other gaps -> None)."""
    if df is None:
        return empty_book()
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = "Estimated" if c == "Status" else None
    return df[COLUMNS]


def daily_allocation(expenses: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    """Spread each expense across days in [start, end], one column per category."""
    idx = pd.date_range(start, end, freq="D")
    out: dict[str, pd.Series] = {}
    if expenses is None or expenses.empty:
        return pd.DataFrame(index=idx)
    for _, r in expenses.iterrows():
        amt, freq, cat = r.get("Amount"), r.get("Frequency"), r.get("Category") or "Other"
        if pd.isna(amt) or not amt or freq not in FREQUENCIES:
            continue
        s = pd.to_datetime(r.get("Start Date"), errors="coerce")
        e = pd.to_datetime(r.get("End Date"), errors="coerce")
        col = out.setdefault(cat, pd.Series(0.0, index=idx))
        if freq == "One-time":
            if pd.notna(s) and s.normalize() in col.index:
                col.loc[s.normalize()] += float(amt)
            continue
        per_day = {"Monthly": amt * 12 / 365, "Weekly": amt / 7, "Yearly": amt / 365}[freq]
        mask = pd.Series(True, index=idx)
        if pd.notna(s):
            mask &= idx >= s
        if pd.notna(e):
            mask &= idx <= e
        col[mask] += float(per_day)
    return pd.DataFrame(out, index=idx).fillna(0.0)


# Drafting ---------------------------------------------------------------------
NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "a dozen": 12, "dozen": 12}
CATEGORY_HINTS = {
    "Ingredients": ["milk", "flour", "sugar", "egg", "butter", "coffee", "bean", "espresso", "cream", "cheese",
                    "bread", "bagel", "syrup", "tea", "fruit", "produce", "oat", "almond", "chocolate", "meat"],
    "Supplies": ["cup", "lid", "napkin", "straw", "sleeve", "bag", "glove", "towel", "soap", "clean", "box",
                 "container", "foil", "wrap"],
    "Equipment": ["grinder", "machine", "blender", "fridge", "oven", "repair", "kettle"],
    "Utilities / Bills": ["electric", "gas bill", "water bill", "internet", "phone"],
    "Marketing": ["flyer", "ad ", "ads", "instagram", "sign", "print"],
}
VENDOR_RE = re.compile(r"\b(?i:went to|shopped at|at|from|bought from)\s+([A-Z][\w&'.]*(?:\s+[A-Z][\w&'.]*)*)")
TOTAL_RE = re.compile(r"(?:spent|paid|total(?:ed)?|came to|cost)\s+(?:about|around|roughly|~)?\s*\$?\s*([\d,]+(?:\.\d{1,2})?)", re.I)
PRICE_RE = re.compile(r"(?:for|at|@)\s*\$\s*([\d,]+(?:\.\d{1,2})?)(?:\s*(?:each|ea))?", re.I)
QTY_RE = re.compile(r"^\s*(\d+(?:\.\d+)?|a dozen|dozen|an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b\s*(.*)$", re.I)


def guess_category(text: str) -> str:
    t = f" {text.lower()} "
    for cat, words in CATEGORY_HINTS.items():
        if any(w in t for w in words):
            return cat
    return "Other"


def last_unit_price(item: str, history: pd.DataFrame) -> float | None:
    """Look up the most recent unit price for a similar line in confirmed history."""
    if history is None or history.empty:
        return None
    key = " ".join(w for w in re.findall(r"[a-z]+", item.lower()) if len(w) > 2)
    if not key:
        return None
    for _, r in history.iloc[::-1].iterrows():
        d = str(r.get("Description", "")).lower()
        words = key.split()
        if words and sum(w in d for w in words) >= max(1, len(words) // 2 + (len(words) > 1)):
            m = re.search(r"@\s*\$([\d.]+)", d)
            if m:
                return float(m.group(1))
    return None


def draft_from_text(text: str, history: pd.DataFrame | None = None) -> dict:
    """Rule-based extraction: vendor, stated total and line items. Returns a draft dict."""
    vendor = ""
    m = VENDOR_RE.search(text)
    if m:
        vendor = m.group(1).strip().rstrip(".")
    total = None
    m = TOTAL_RE.search(text)
    if m:
        total = float(m.group(1).replace(",", ""))

    body = TOTAL_RE.sub("", text)
    body = VENDOR_RE.sub("", body)
    body = re.sub(r"^\s*(?:i\s+)?(?:bought|got|picked up|purchased)\s+", "", body, flags=re.I)
    parts = re.split(r"\.(?=\s|$)|[;\n]|,\s*|\s+and\s+|\s+plus\s+", body)
    lines = []
    for p in parts:
        p = re.sub(r"^\s*(?:and|plus|also)\s+", "", p.strip(), flags=re.I)
        p = re.sub(r"^\s*(?:i\s+)?(?:bought|got|picked up|purchased)\s+", "", p, flags=re.I)
        if len(p) < 3:
            continue
        price = None
        pm = PRICE_RE.search(p)
        if pm:
            price = float(pm.group(1).replace(",", ""))
            p = PRICE_RE.sub("", p).strip()
        qm = QTY_RE.match(p)
        if not qm:
            continue
        q_raw, rest = qm.group(1).lower(), qm.group(2)
        qty = float(NUM_WORDS.get(q_raw, q_raw)) if not q_raw.replace(".", "").isdigit() else float(q_raw)
        rest = re.sub(r"^(?:x\s+|of\s+)", "", rest.strip(), flags=re.I)
        if not rest or rest.lower().startswith(("dollar", "$", "about", "around")):
            continue
        name = re.sub(r"\b(?:bags?|gallons?|cases?|boxes?|packs?|sleeves?)\s+of\s+", lambda x: x.group(0), rest)
        name = name[0].upper() + name[1:]
        unit = price if price is not None else last_unit_price(name, history)
        lines.append({
            "Item": name, "Qty": qty, "Unit price": unit,
            "Category": guess_category(name),
            "Source": "stated" if price is not None else ("last invoice" if unit is not None else "needs price"),
        })
    return {"vendor": vendor, "stated_total": total, "lines": lines, "text": text}


def draft_summary(lines: pd.DataFrame, stated_total: float | None) -> tuple[float, float | None, list[str]]:
    lines = lines.copy()
    lines["Line total"] = lines["Qty"].astype(float) * pd.to_numeric(lines["Unit price"], errors="coerce")
    priced = lines["Line total"].fillna(0).sum()
    gap = None if stated_total is None else round(stated_total - priced, 2)
    issues = []
    missing = lines[lines["Unit price"].isna()]["Item"].tolist()
    if missing:
        issues.append("Needs a price: " + ", ".join(map(str, missing)))
    if gap is not None and abs(gap) >= 0.01:
        issues.append(f"Lines don't add up to the stated total (unaccounted ${gap:,.2f})")
    return priced, gap, issues


# Drafts -> book -------------------------------------------------------------------------------
DRAFT_COLUMNS = ["Item", "Qty", "Unit price", "Category", "Source"]


def draft_lines(lines: list[dict] | None) -> pd.DataFrame:
    """Draft line items as an editable table (Qty defaults to 1, prices numeric); one blank row if there are none."""
    df = pd.DataFrame(lines or [], columns=DRAFT_COLUMNS)
    if df.empty:
        df = pd.DataFrame([{"Item": "", "Qty": 1.0, "Unit price": None, "Category": "Other", "Source": "manual"}])
    df["Qty"] = pd.to_numeric(df["Qty"], errors="coerce").fillna(1.0)
    df["Unit price"] = pd.to_numeric(df["Unit price"], errors="coerce")
    return df


def post_draft(lines: pd.DataFrame, vendor: str, when: date, status: str, gap: float | None,
               estimated: bool, document: str | None = None, receipt_path: str | None = None) -> list[dict]:
    """Book rows (one-time expenses) for every named, priced line. `estimated` ("post anyway") marks them
    Estimated and books any gap to the stated total as an unitemized remainder. `document` (a receipt's file
    name) is noted in each description, so it's kept even where the file itself isn't stored."""
    note = f" (receipt: {document})" if document else ""
    totals = lines["Qty"].astype(float) * pd.to_numeric(lines["Unit price"], errors="coerce")
    rows = []
    for (_, r), tot in zip(lines.iterrows(), totals):
        if not str(r["Item"]).strip() or pd.isna(tot):
            continue
        rows.append({"Category": r["Category"] or "Other",
                     "Description": f"{r['Item']} ×{r['Qty']:g} @ ${r['Unit price']:.2f}{note}",
                     "Vendor": vendor, "Amount": round(float(tot), 2), "Frequency": "One-time",
                     "Start Date": when, "End Date": None, "Status": "Estimated" if estimated else status,
                     "Receipt": receipt_path})
    if estimated and gap:
        rows.append({"Category": "Other", "Description": "Unitemized remainder of receipt", "Vendor": vendor,
                     "Amount": round(float(gap), 2), "Frequency": "One-time", "Start Date": when,
                     "End Date": None, "Status": "Estimated", "Receipt": receipt_path})
    return rows


def book_from_csv(df: pd.DataFrame) -> pd.DataFrame:
    """An expense book read back from a downloaded CSV (dates parsed; Vendor/Status filled in if absent)."""
    for c in ("Start Date", "End Date"):
        df[c] = pd.to_datetime(df[c], errors="coerce").dt.date
    for c in ("Vendor", "Status", "Receipt"):
        if c not in df:
            df[c] = {"Status": "Estimated", "Vendor": ""}.get(c)
    df["Receipt"] = df["Receipt"].where(df["Receipt"].notna() & (df["Receipt"] != ""), None)
    return df[COLUMNS]


def period_allocation(book: pd.DataFrame, start: date, end: date) -> tuple[pd.DataFrame, float]:
    """Daily allocation for [start, end] and its total."""
    alloc = daily_allocation(book, start, end)
    return alloc, float(alloc.values.sum()) if not alloc.empty else 0.0


# Reading purchases with Claude ------------------------------------------------------------------
def extract_with_claude(text: str | None, file_bytes: bytes | None, media_type: str | None, api_key: str,
                        model: str = "claude-sonnet-5-5") -> dict:
    """Ask Claude to read a purchase description and/or a receipt (image or PDF) into a draft:
    {vendor, date, stated_total, lines: [{Item, Qty, Unit price, Category, Source}]}. Prices are never guessed."""
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    content = []
    if file_bytes is not None:
        data = base64.standard_b64encode(file_bytes).decode()
        if media_type == "application/pdf":
            content.append({"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": data}})
        else:
            content.append({"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}})
    content.append({"type": "text", "text": (
        "Extract this cafe purchase as JSON only, no prose: {\"vendor\": str, \"date\": \"YYYY-MM-DD\" or null, "
        "\"stated_total\": number or null, \"lines\": [{\"Item\": str, \"Qty\": number, \"Unit price\": number or null, "
        f"\"Category\": one of {EXPENSE_CATEGORIES}}}]}}. Use null for anything not stated; never guess prices.\n\n"
        + (text or ""))})
    resp = client.messages.create(model=model, max_tokens=1200, messages=[{"role": "user", "content": content}])
    raw = "".join(b.text for b in resp.content if b.type == "text")
    raw = raw[raw.find("{"): raw.rfind("}") + 1]
    out = json.loads(raw)
    for ln in out.get("lines", []):
        ln["Source"] = "receipt" if file_bytes is not None else ("stated" if ln.get("Unit price") is not None else "needs price")
    return out


# Saving the book ------------------------------------------------------------------------------------
# The database only accepts Document-backed with a stored receipt (document_path). An expense marked
# Document-backed without one (e.g. posted in local mode, or typed in by hand) is saved as Confirmed.
UNSTORED_DOCUMENT_STATUS = "Confirmed"


def complete_rows(book: pd.DataFrame) -> list[dict]:
    """The book's complete rows as dicts with real dates. Rows without an amount, start date or valid frequency
    (e.g. one still being typed in the editor) are left out."""
    rows = []
    for r in book.to_dict("records"):
        amount, start = r.get("Amount"), pd.to_datetime(r.get("Start Date"), errors="coerce")
        if amount is None or pd.isna(amount) or pd.isna(start) or r.get("Frequency") not in FREQUENCIES:
            continue
        end = pd.to_datetime(r.get("End Date"), errors="coerce")
        rows.append({**r, "Start Date": start.date(), "End Date": None if pd.isna(end) else end.date()})
    return rows


def to_db_rows(book: pd.DataFrame, business_id: str) -> list:
    """The book as database rows (complete rows only)."""
    from models.schemas import ExpenseRow

    rows = []
    for r in complete_rows(book):
        receipt = r.get("Receipt") if isinstance(r.get("Receipt"), str) and r.get("Receipt") else None
        if r.get("Status") == "Document-backed" and not receipt:
            r["Status"] = UNSTORED_DOCUMENT_STATUS
        rows.append(ExpenseRow.from_book(business_id, r, document_path=receipt))
    return rows


def from_db_rows(rows: list[dict]) -> pd.DataFrame:
    """Database rows back into the book's columns."""
    if not rows:
        return empty_book()
    db = pd.DataFrame(rows)
    df = pd.DataFrame({
        "Category": db["category"], "Description": db["description"].fillna(""), "Vendor": db["vendor"].fillna(""),
        "Amount": db["amount"].astype(float), "Frequency": db["frequency"],
        "Start Date": pd.to_datetime(db["incurred_on"]).dt.date,
        "End Date": [pd.Timestamp(v).date() if v else None for v in db["ends_on"]],
        "Status": db["status"],
        "Receipt": [p or None for p in db.get("document_path", pd.Series([None] * len(db)))],
    })
    return df[COLUMNS]


def save_book(client, business_id: str, book: pd.DataFrame) -> int:
    """Replace the business's expenses with the book, then delete stored receipts no expense uses any more."""
    from models.repositories import expenses as repo
    from services import receipts
    rows = to_db_rows(book, business_id)
    saved = repo.replace(client, business_id, rows)
    if receipts.available(client):
        receipts.remove_unused(client, business_id, {r.document_path for r in rows if r.document_path})
    return saved


def load_book(client, business_id: str) -> pd.DataFrame:
    from models.repositories import expenses as repo
    return from_db_rows(repo.fetch(client, business_id))
