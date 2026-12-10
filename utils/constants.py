"""Fixed vocabularies shared by ingestion, metrics, the analyst, expenses and the pages."""

from __future__ import annotations

# Time of day -------------------------------------------------------------------------------
DAYPARTS = ["Morning", "Midday", "Afternoon", "Evening"]
DAYPART_HOURS = {"Morning": "before 11 am", "Midday": "11 am–1 pm", "Afternoon": "1–5 pm", "Evening": "after 5 pm"}
DAYPART_BINS = [-1, 10, 12, 16, 24]  # hour edges for DAYPARTS: (-1,10] (10,12] (12,16] (16,24]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# Approved metric vocabulary (the AI analyst may only ask for these) -------------------------
METRICS = ["net_sales", "gross_sales", "transactions", "avg_ticket", "tips", "discounts", "refunds", "units"]
DIMENSIONS = ["day", "week", "month", "weekday", "daypart", "hour", "category", "item", "dining_option"]
MONEY_METRICS = {"net_sales", "gross_sales", "avg_ticket", "tips", "discounts", "refunds"}
METRIC_LABEL = {"net_sales": "net sales", "gross_sales": "gross sales", "transactions": "transactions",
                "avg_ticket": "average ticket", "tips": "tips", "discounts": "discounts", "refunds": "refunds",
                "units": "units sold"}

# Expenses -----------------------------------------------------------------------------------
EXPENSE_CATEGORIES = ["Rent", "Payroll", "Utilities / Bills", "Supplies", "Ingredients", "Insurance",
                      "Marketing", "Equipment", "Loan / Debt", "Taxes", "Other"]
FREQUENCIES = ["Monthly", "Weekly", "Yearly", "One-time"]
STATUSES = ["Estimated", "Confirmed", "Document-backed"]
