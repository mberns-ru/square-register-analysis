"""Loading, cleaning and aggregation of Square transaction / item exports."""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd

from utils.dates import file_period, prior_range, range_label
from utils.money import parse_money
from utils.timeparts import daypart, parse_hour

MONEY_COLS = [
    "Gross Sales", "Discounts", "Service Charges", "Net Sales", "Gift Card Sales",
    "Tax", "Tip", "Partial Refunds", "Total Collected", "Fees", "Net Total", "Card", "Cash",
    "Square Gift Card", "Other Tender", "Cash App",
]
ITEM_MONEY_COLS = ["Gross Sales", "Discounts", "Net Sales", "Tax"]

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@dataclass
class LoadReport:
    files: int = 0
    rows_read: int = 0
    rows_kept: int = 0
    unreadable: list[str] = field(default_factory=list)
    bad_dates: int = 0
    duplicates: int = 0
    voided: int = 0
    extra: dict[str, int] = field(default_factory=dict)


TX_KEEP = set(MONEY_COLS) | {"Date", "Time", "Transaction ID", "Payment ID", "Event Type", "Location",
                              "Dining Option", "Customer ID", "Staff Name", "Refund Reason", "Transaction Status",
                              "Deposit ID", "Source", "Channel"}
ITEM_KEEP = set(ITEM_MONEY_COLS) | {"Date", "Time", "Category", "Item", "Qty", "Price Point Name", "Transaction ID",
                                   "Payment ID", "Event Type", "Location", "Dining Option", "Channel"}
Source = tuple  # (display name, bytes | Path)


# French Square exports -------------------------------------------------------------------------------
# UNVERIFIED: these are the French column names and values Square most likely uses, written without a real French
# export at hand. Check them against one (and add any missing) before relying on French uploads. Matching ignores
# case, accents and extra spaces.
FRENCH_HEADERS = {
    "date": "Date", "heure": "Time", "ventes brutes": "Gross Sales", "remises": "Discounts", "reductions": "Discounts",
    "frais de service": "Service Charges", "ventes nettes": "Net Sales",
    "ventes de cartes-cadeaux": "Gift Card Sales", "taxe": "Tax", "taxes": "Tax", "pourboire": "Tip",
    "pourboires": "Tip", "remboursements partiels": "Partial Refunds", "total encaisse": "Total Collected",
    "total percu": "Total Collected", "source": "Source", "carte": "Card", "especes": "Cash",
    "carte-cadeau square": "Square Gift Card", "autre moyen de paiement": "Other Tender",
    "autre mode de paiement": "Other Tender", "frais": "Fees", "total net": "Net Total", "cash app": "Cash App",
    "id de transaction": "Transaction ID", "id de paiement": "Payment ID",
    "nom du membre de l'equipe": "Staff Name", "nom de l'employe": "Staff Name", "type d'evenement": "Event Type",
    "emplacement": "Location", "etablissement": "Location", "option de restauration": "Dining Option",
    "mode de service": "Dining Option", "id du client": "Customer ID", "id client": "Customer ID",
    "motif du remboursement": "Refund Reason", "raison du remboursement": "Refund Reason",
    "statut de la transaction": "Transaction Status", "id de depot": "Deposit ID", "id du virement": "Deposit ID",
    "canal": "Channel", "categorie": "Category", "article": "Item", "qte": "Qty", "quantite": "Qty",
    "nom du point de prix": "Price Point Name", "variante": "Price Point Name",
}
FRENCH_VALUES = {
    "Event Type": {"paiement": "Payment", "remboursement": "Refund"},
    "Transaction Status": {"terminee": "Complete", "completee": "Complete", "effectuee": "Complete",
                           "annulee": "Voided"},
}


def _norm(text: str) -> str:
    import unicodedata
    plain = "".join(c for c in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(c))
    return " ".join(plain.replace("\u2019", "'").lower().split())


def localize(df: pd.DataFrame) -> pd.DataFrame:
    """A French export in the English shape: column names and values mapped, dates (day first) as YYYY-MM-DD.
    English exports pass through unchanged."""
    mapping = {c: FRENCH_HEADERS[_norm(c)] for c in df.columns
               if _norm(c) in FRENCH_HEADERS and FRENCH_HEADERS[_norm(c)] != c}
    if not mapping:
        return df
    df = df.rename(columns=mapping)
    df = df.loc[:, ~df.columns.duplicated()]
    for col, values in FRENCH_VALUES.items():
        if col in df.columns:
            df[col] = df[col].map(lambda v: values.get(_norm(v), v))
    if "Date" in df.columns:
        parsed = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
        df["Date"] = parsed.dt.strftime("%Y-%m-%d").fillna("")  # unparseable stays blank: rejected as a bad date
    return df


def _read(src) -> pd.DataFrame:
    """One export as text columns (blank cells stay ""). Uses pandas' pyarrow CSV engine, which is faster; files it
    can't parse (or no pyarrow) fall back to the default engine, so what is accepted doesn't change."""
    data = src if isinstance(src, (bytes, bytearray)) else Path(src).read_bytes()
    try:
        df = pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False, engine="pyarrow")
    except Exception:  # noqa: BLE001 - pyarrow missing, or stricter about a malformed file
        df = pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False)
    df = localize(df)
    return df[[c for c in df.columns if c in TX_KEEP or c in ITEM_KEEP]]


def _try_read(src) -> pd.DataFrame | None:
    try:
        return _read(src)
    except Exception:  # noqa: BLE001
        return None


READ_THREADS = 8  # files are read in parallel (most of the time is spent outside the GIL)


def _load(sources: list[Source], kind: str) -> tuple[pd.DataFrame, LoadReport]:
    from concurrent.futures import ThreadPoolExecutor

    rep = LoadReport(files=len(sources))
    with ThreadPoolExecutor(max_workers=max(1, min(READ_THREADS, len(sources)))) as pool:
        read = list(pool.map(_try_read, [src for _, src in sources]))
    frames, seen = [], {}
    for (name, _), df in zip(sources, read):  # in the given order, as if read one by one
        period = file_period(name)
        if period in seen:  # same month uploaded twice
            rep.extra["Duplicate files skipped"] = rep.extra.get("Duplicate files skipped", 0) + 1
            continue
        if df is None or "Date" not in df.columns:
            rep.unreadable.append(name)
            continue
        seen[period] = name
        frames.append(df)
    if not frames:
        return pd.DataFrame(), rep

    df = pd.concat(frames, ignore_index=True)
    del frames
    df, _ = _clean(df, kind, rep)
    return df.reset_index(drop=True), rep


REJECT_BAD_DATE = "Unparseable date"
REJECT_DUPLICATE = "Duplicate payment (same Payment ID and event type)"
REJECT_DUPLICATE_ID = "Duplicate Transaction ID"


def _clean(df: pd.DataFrame, kind: str, rep: LoadReport, keep_voided: bool = False) -> tuple[pd.DataFrame, dict]:
    """Parse and filter raw rows (index labels are preserved). Returns the cleaned rows and {index: reason} for
    every rejected row. Voided rows are counted in rep.voided and dropped unless keep_voided."""
    rejected: dict = {}
    money = MONEY_COLS if kind == "transactions" else ITEM_MONEY_COLS
    rep.rows_read = len(df)
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    bad = df["Date"].isna()
    rep.bad_dates = int(bad.sum())
    rejected.update(dict.fromkeys(df.index[bad], REJECT_BAD_DATE))
    df = df.dropna(subset=["Date"])
    for c in money:
        if c in df.columns:
            df[c] = parse_money(df[c])
    if "Qty" in df.columns:
        df["Qty"] = pd.to_numeric(df["Qty"], errors="coerce").fillna(0)
    if "Time" in df.columns:
        df["Hour"] = parse_hour(df["Time"])
        df["Daypart"] = daypart(df["Hour"])
    df["Day"] = df["Date"].dt.normalize()

    before = df.index
    if kind == "transactions" and "Payment ID" in df.columns and (df["Payment ID"] != "").any():
        df = df.drop_duplicates(subset=["Payment ID", "Event Type"] if "Event Type" in df.columns else ["Payment ID"])
    rep.duplicates = len(before) - len(df)
    rejected.update(dict.fromkeys(before.difference(df.index), REJECT_DUPLICATE))

    voided = df["Transaction Status"].eq("Voided") if "Transaction Status" in df.columns else \
        pd.Series(False, index=df.index)
    rep.voided = int(voided.sum())
    live = df[~voided]
    report_extras(live, kind, rep)
    rep.rows_kept = len(live)
    return (df if keep_voided else live), rejected


def report_extras(live: pd.DataFrame, kind: str, rep: LoadReport) -> None:
    """Expected-but-notable counts for the Data quality card, from the rows that are kept."""
    if kind == "transactions":
        pay = live["Event Type"].eq("Payment") if "Event Type" in live.columns else pd.Series(True, index=live.index)
        if "Customer ID" in live.columns:
            rep.extra["Payments without a customer"] = int((pay & live["Customer ID"].eq("")).sum())
        if "Cash" in live.columns and "Deposit ID" in live.columns:
            rep.extra["Cash sales (no deposit, expected)"] = int((pay & (live["Cash"] > 0) & live["Deposit ID"].eq("")).sum())
        rep.extra["Refund rows"] = int((~pay).sum())
    elif "Category" in live.columns:
        rep.extra["Items with no category"] = int(live["Category"].eq("").sum())


@dataclass
class PreparedUpload:
    """One export file, ready to save: what was received, what was rejected and why, and the cleaned rows."""
    kind: str
    file_name: str
    period_start: date | None
    period_end: date | None
    raw: list[dict]           # every row as received (the columns the app uses), in file order
    rejected: list[dict]      # {row_number (1-based), reason, data}
    rows: pd.DataFrame        # cleaned rows incl. voided ones, with a 1-based "row_number" column
    report: LoadReport


def prepare_upload(name: str, src, kind: str) -> PreparedUpload:
    """Read and clean one export file for saving to the database. Raises ValueError if it isn't a Square export."""
    try:
        raw = _read(src)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"{name} couldn't be read as CSV: {e}") from e
    if "Date" not in raw.columns:
        raise ValueError(f"{name} doesn't look like a Square {kind} export (no Date column)")
    rep = LoadReport(files=1)
    df, rejected = _clean(raw.copy(), kind, rep, keep_voided=True)
    if kind == "transactions" and "Transaction ID" in df.columns:
        dup = df["Transaction ID"].duplicated()
        rejected.update(dict.fromkeys(df.index[dup], REJECT_DUPLICATE_ID))
        df = df[~dup]
    raw_rows = raw.to_dict("records")
    df = df.assign(row_number=df.index + 1)
    period = file_period(name)
    start = end = None
    if period != name:
        start, end = date.fromisoformat(period[:10]), date.fromisoformat(period[11:])
    return PreparedUpload(kind=kind, file_name=name, period_start=start, period_end=end, raw=raw_rows,
                          rejected=[{"row_number": i + 1, "reason": r, "data": raw_rows[i]}
                                    for i, r in sorted(rejected.items())],
                          rows=df.reset_index(drop=True), report=rep)


def load_dataset(tx_sources: list[Source], item_sources: list[Source]) -> dict:
    """Read, clean and aggregate a set of exports. Callers cache the result per signature() of the sources."""
    tx, tx_rep = _load(tx_sources, "transactions") if tx_sources else (pd.DataFrame(), None)
    items, it_rep = _load(item_sources, "items") if item_sources else (pd.DataFrame(), None)
    return {"tx": tx, "items": items, "tx_report": tx_rep, "items_report": it_rep,
            "daily": daily_table(tx) if not tx.empty else pd.DataFrame()}


def local_sources(kind: str) -> list[Source]:
    folder = DATA_DIR / kind
    if not folder.is_dir():
        return []
    return [(p.name, p) for p in sorted(folder.glob("*.csv"))]


def signature(sources: list[Source]) -> tuple:
    out = []
    for name, src in sources:
        if isinstance(src, Path):
            st_ = src.stat()
            out.append((name, st_.st_size, st_.st_mtime))
        else:
            out.append((name, len(src), hashlib.md5(src[:65536] + src[-65536:]).hexdigest()))
    return tuple(out)


# Aggregates -------------------------------------------------------------------
def daily_table(tx: pd.DataFrame) -> pd.DataFrame:
    """One row per calendar day across the whole dataset. Refunds are netted in."""
    if tx.empty:
        return pd.DataFrame()
    is_pay = tx["Event Type"].eq("Payment") if "Event Type" in tx.columns else pd.Series(True, index=tx.index)
    g = tx.groupby("Day")
    d = pd.DataFrame({
        "Gross Sales": g["Gross Sales"].sum(),
        "Net Sales": g["Net Sales"].sum(),
        "Tips": g["Tip"].sum(),
        "Tax": g["Tax"].sum(),
        "Discounts": g["Discounts"].sum(),
        "Processing Fees": -g["Fees"].sum(),
        "Total Collected": g["Total Collected"].sum(),
    })
    d["Transactions"] = is_pay.groupby(tx["Day"]).sum()
    d["Refunds"] = -tx.loc[~is_pay].groupby("Day")["Net Sales"].sum()
    idx = pd.date_range(d.index.min(), d.index.max(), freq="D")
    d = d.reindex(idx, fill_value=0).fillna(0)
    d["Avg Ticket"] = (d["Net Sales"] / d["Transactions"]).where(d["Transactions"] > 0)
    d.index.name = "Day"
    return d


@dataclass
class Ctx:
    tx_all: pd.DataFrame
    items_all: pd.DataFrame
    tx: pd.DataFrame
    items: pd.DataFrame
    daily_all: pd.DataFrame
    daily: pd.DataFrame
    start: date
    end: date
    window: int
    tx_report: LoadReport | None
    items_report: LoadReport | None

    @property
    def has_tx(self) -> bool:
        return not self.tx.empty

    @property
    def has_items(self) -> bool:
        return not self.items.empty

    def prior_range(self) -> tuple[date, date]:
        return prior_range(self.start, self.end)

    def range_label(self) -> str:
        return range_label(self.start, self.end)


def make_ctx(ds: dict, start: date, end: date, window: int = 7) -> Ctx:
    """The data a page or API request works on: everything loaded, plus the [start, end] slice."""
    from utils.dates import filter_range
    daily_all = ds["daily"]
    return Ctx(
        tx_all=ds["tx"], items_all=ds["items"],
        tx=filter_range(ds["tx"], start, end), items=filter_range(ds["items"], start, end),
        daily_all=daily_all,
        daily=filter_range(daily_all, start, end).reindex(pd.date_range(start, end), fill_value=0)
        if not daily_all.empty else daily_all,
        start=start, end=end, window=window, tx_report=ds["tx_report"], items_report=ds["items_report"],
    )


def data_range(ds: dict) -> tuple[date, date] | None:
    """First and last day with data (transactions, else items)."""
    base = ds["tx"] if not ds["tx"].empty else ds["items"]
    if base.empty:
        return None
    return base["Day"].min().date(), base["Day"].max().date()
