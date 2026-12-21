"""Privacy-safe browser Core Web Vitals beacon."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field

from app.infra.limiter import RATE_LIMIT_READ, limiter
from app.infra.observability import record_web_vital

router = APIRouter(prefix="/api/vitals", tags=["observability"])

VitalName = Literal["LCP", "INP", "CLS", "TTFB"]
VitalRating = Literal["good", "needs-improvement", "poor"]
VitalRoute = Literal["home", "post", "search", "admin", "reader", "content", "other"]


class WebVitalReport(BaseModel):
    """One aggregated browser measurement; deliberately no URL or identity."""

    name: VitalName
    value: float = Field(ge=0, le=600_000, allow_inf_nan=False)
    rating: VitalRating
    route: VitalRoute = "other"


@router.post("", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def report_web_vital(request: Request, payload: WebVitalReport) -> Response:  # noqa: ARG001
    """Accept a browser beacon and fold it into the Prometheus histograms.

    The endpoint has no success body and stores no per-report rows. Invalid or
    non-finite values are rejected by Pydantic before they reach a histogram.
    """
    record_web_vital(payload.name, payload.value, payload.rating, payload.route)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
