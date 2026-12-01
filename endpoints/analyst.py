"""Ask the AI analyst (approved metric functions only; LLM via the router, else the built-in planner)."""

from __future__ import annotations

import os
from datetime import timedelta

from fastapi import APIRouter, Depends

import config
from endpoints.deps import Access, business_access, business_data
from models.repositories import analyst_log
from models.schemas import AnswerOut, AskRequest
from services.analyst.llm.router import LLMRouter
from services.analyst.service import ask, log_question
from services.ingestion import data_range
from services.metrics import Metrics
from utils.dates import Period, range_label

router = APIRouter(prefix="/businesses/{business_id}/analyst", tags=["analyst"])


def llm_router() -> LLMRouter:
    """Same routing as the app: config.LLM_DEFAULT then LLM_FALLBACKS; ANTHROPIC_MODEL overrides the Claude model."""
    default = config.LLM_DEFAULT
    if default.startswith("anthropic:") and os.environ.get("ANTHROPIC_MODEL"):
        default = f"anthropic:{os.environ['ANTHROPIC_MODEL']}"
    return LLMRouter({"anthropic": os.environ.get("ANTHROPIC_API_KEY")}, default, config.LLM_FALLBACKS)


@router.post("/ask", response_model=AnswerOut)
def ask_question(body: AskRequest, ds: dict = Depends(business_data), access: Access = Depends(business_access),
                 llms: LLMRouter = Depends(llm_router)):
    lo, hi = data_range(ds) or (None, None)
    if lo is None:
        return AnswerOut(text="There's no sales data yet. Upload your Square exports first.", calls=[], engine="none")
    end = min(body.end or hi, hi)  # default range: as the app's (the last DEFAULT_RANGE_DAYS days of data)
    start = max(body.start or end - timedelta(days=config.DEFAULT_RANGE_DAYS - 1), lo)
    default = Period(start, end, range_label(start, end))
    answer = ask(body.question, Metrics(ds["tx"], ds["items"]), default, lo, hi, 7, router=llms, provider=body.provider)
    log_question(access.client, access.business_id, body.question, answer)
    return AnswerOut.from_answer(answer)


@router.get("/questions")
def recent_questions(access: Access = Depends(business_access)) -> list[dict]:
    """The business's most recent analyst questions (any member)."""
    return analyst_log.recent(access.client, access.business_id)
