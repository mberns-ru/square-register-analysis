"""Ask the AI analyst (approved metric functions only; LLM via the router, else the built-in planner)."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, status

import config
from endpoints.deps import Access, analyst_user, business_access, business_data, current_account
from services.auth import Account
from models.repositories import analyst_log
from models.schemas import AnswerOut, AskRequest
from services.analyst.llm.router import LLMRouter, from_settings
from services.analyst.service import ask, log_question
from services.ingestion import data_range
from services.metrics import Metrics
from utils.dates import Period, range_label

router = APIRouter(prefix="/businesses/{business_id}/analyst", tags=["analyst"])
models_router = APIRouter(tags=["analyst"])


def llm_router() -> LLMRouter:
    """Same routing as the app (keys and model overrides from the environment)."""
    s = config.get_settings()
    return from_settings(s.lookup, s.llm_default, s.llm_fallbacks, s.llm_choices)


@router.post("/ask", response_model=AnswerOut)
def ask_question(body: AskRequest, ds: dict = Depends(business_data), access: Access = Depends(analyst_user),
                 llms: LLMRouter = Depends(llm_router)):
    if body.provider and not llms.allowed(body.provider):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"Model {body.provider!r} isn't available. Choose one of: {[r for r, _ in llms.options()]}")
    lo, hi = data_range(ds) or (None, None)
    if lo is None:
        return AnswerOut(text="There's no sales data yet. Upload your Square exports first.", calls=[], engine="none")
    end = min(body.end or hi, hi)  # default range: as the app's (the last DEFAULT_RANGE_DAYS days of data)
    start = max(body.start or end - timedelta(days=config.get_settings().default_range_days - 1), lo)
    default = Period(start, end, range_label(start, end))
    history = [t.model_dump() for t in body.history]
    answer = ask(body.question, Metrics(ds["tx"], ds["items"]), default, lo, hi, 7, history, router=llms,
                 provider=body.provider)
    log_question(access.client, access.business_id, body.question, answer)
    return AnswerOut.from_answer(answer)


@models_router.get("/analyst/models")
def analyst_models(_: Account = Depends(current_account), llms: LLMRouter = Depends(llm_router)) -> list[dict]:
    """Models the analyst can use right now (a provider key is set); pass one as "provider" when asking.
    Empty means the built-in planner answers."""
    return [{"route": r, "label": label} for r, label in llms.options()]


@router.get("/questions")
def recent_questions(access: Access = Depends(business_access)) -> list[dict]:
    """The business's most recent analyst questions (any member)."""
    return analyst_log.recent(access.client, access.business_id)
