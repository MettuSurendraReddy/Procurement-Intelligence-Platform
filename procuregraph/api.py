import secrets
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from .cli import (
    DEFAULT_DATABASE,
    DEFAULT_PUBLIC_COMPARISON_CATALOG,
    DEFAULT_PUBLIC_COMPARISON_REQUEST,
    DEFAULT_PUBLIC_REVIEWS,
    DEFAULT_WORKFLOW_DATABASE,
)
from .catalog import load_json
from .dashboard import render_public_dashboard
from .models import DataValidationError
from .comparison_workflow import build_comparison_workflow
from .public_review import public_review_status, record_public_review
from .workflow import build_workflow


class WorkflowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: str = Field(min_length=1, max_length=128)
    category: str = Field(min_length=1, max_length=120)
    material: str = Field(min_length=1, max_length=120)
    size: str = Field(min_length=1, max_length=64)
    powder_free: StrictBool
    sterile: StrictBool
    max_unit_price_eur: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
    )


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]


class ComparisonReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Literal["approve", "reject", "request_information"]
    information_requests: list[StrictStr] | None = None

    @model_validator(mode="after")
    def validate_information_requests(self) -> "ComparisonReviewRequest":
        requests = self.information_requests
        if self.decision == "request_information":
            if not requests or len(requests) > 10:
                raise ValueError(
                    "request_information requires 1 to 10 information_requests"
                )
            if any(not item.strip() or len(item) > 500 for item in requests):
                raise ValueError(
                    "information_requests must contain non-empty entries up to 500 characters"
                )
        elif requests is not None:
            raise ValueError(
                "information_requests is only valid for request_information"
            )
        return self


class ComparisonDemoRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        json_schema_extra={
            "example": {
                "request_id": "clinic-glove-request-001",
                "required_gloves": 50000,
                "required_sizes": ["M", "L"],
                "material": "nitrile",
                "required_standards": ["EN 455-1", "EN 455-2"],
                "max_aql": 1.5,
            }
        },
    )

    request_id: StrictStr = Field(
        min_length=1,
        max_length=128,
        examples=["clinic-glove-request-001"],
    )
    required_gloves: StrictInt = Field(gt=0, examples=[50000])
    required_sizes: list[StrictStr] = Field(min_length=1, examples=[["M", "L"]])
    required_quantities_by_size: dict[StrictStr, StrictInt] | None = Field(
        default=None,
        max_length=20,
        description=(
            "Optional exact quantity per requested size. When supplied, quantities "
            "must cover every required size and sum to required_gloves."
        ),
    )
    material: StrictStr = Field(
        min_length=1,
        max_length=120,
        examples=["nitrile"],
    )
    required_standards: list[StrictStr] = Field(
        min_length=1,
        examples=[["EN 455-1", "EN 455-2"]],
    )
    max_aql: StrictFloat | StrictInt = Field(gt=0, examples=[1.5])

    @field_validator("request_id", "material")
    @classmethod
    def reject_placeholder_text(cls, value: str) -> str:
        if value.casefold() in {"string", "placeholder", "your value", "todo", "tbd"}:
            raise ValueError("must be a real value, not a placeholder")
        return value

    @field_validator("required_sizes", "required_standards")
    @classmethod
    def reject_placeholder_items(cls, values: list[str]) -> list[str]:
        placeholders = {"string", "placeholder", "your value", "todo", "tbd"}
        if any(not value.strip() for value in values):
            raise ValueError("items must not be empty")
        if any(value.casefold() in placeholders for value in values):
            raise ValueError("items must be real values, not placeholders")
        return values

    @model_validator(mode="after")
    def validate_size_quantities(self) -> "ComparisonDemoRequest":
        normalized_sizes = [size.casefold() for size in self.required_sizes]
        if len(normalized_sizes) != len(set(normalized_sizes)):
            raise ValueError("required_sizes must not contain duplicates")
        quantities = self.required_quantities_by_size
        if quantities is None:
            return self
        normalized_size_set = set(normalized_sizes)
        normalized_quantities: dict[str, int] = {}
        for size, quantity in quantities.items():
            key = size.strip().casefold()
            if not key or key in normalized_quantities:
                raise ValueError(
                    "required_quantities_by_size must use unique non-empty size names"
                )
            if quantity <= 0:
                raise ValueError(
                    "required_quantities_by_size values must be positive integers"
                )
            normalized_quantities[key] = quantity
        if set(normalized_quantities) != normalized_size_set:
            raise ValueError(
                "required_quantities_by_size must include exactly required_sizes"
            )
        if sum(normalized_quantities.values()) != self.required_gloves:
            raise ValueError(
                "required_quantities_by_size must sum to required_gloves"
            )
        return self


@contextmanager
def _workflow_graph(
    state_database: Path,
    graph_builder: Callable[[Any], Any] = build_workflow,
) -> Iterator[Any]:
    state_database.parent.mkdir(parents=True, exist_ok=True)
    with SqliteSaver.from_conn_string(str(state_database)) as checkpointer:
        yield graph_builder(checkpointer)


def _workflow_config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}


def _format_result(result: dict[str, Any], thread_id: str) -> dict[str, Any]:
    output = dict(result)
    interruptions = output.pop("__interrupt__", ())
    if interruptions:
        output["interrupt"] = [
            item.value if hasattr(item, "value") else str(item)
            for item in interruptions
        ]
    output["thread_id"] = thread_id
    return output


def _format_snapshot(snapshot: Any, thread_id: str) -> dict[str, Any]:
    if not snapshot.values:
        raise HTTPException(status_code=404, detail="Workflow not found")
    output = dict(snapshot.values)
    interruptions = [
        item
        for task in snapshot.tasks
        for item in getattr(task, "interrupts", ())
    ]
    if interruptions:
        output["interrupt"] = [
            item.value if hasattr(item, "value") else str(item)
            for item in interruptions
        ]
    output["thread_id"] = thread_id
    return output


def create_app(
    catalog_database: Path = DEFAULT_DATABASE,
    state_database: Path = DEFAULT_WORKFLOW_DATABASE,
    public_request_file: Path = DEFAULT_PUBLIC_COMPARISON_REQUEST,
    public_catalog_file: Path = DEFAULT_PUBLIC_COMPARISON_CATALOG,
    public_reviews_file: Path = DEFAULT_PUBLIC_REVIEWS,
) -> FastAPI:
    app = FastAPI(
        title="ProcureGraph",
        description=(
            "Local synthetic-data procurement comparison API. "
            "Recommendations require human review; no purchasing action is available."
        ),
        version="0.1.0",
    )
    app.state.public_review_token = secrets.token_urlsafe(32)

    @app.middleware("http")
    async def prevent_public_review_caching(request: Request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith(
            "/api/v1/public-comparison/"
        ):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "catalog_ready": catalog_database.is_file(),
        }

    def get_public_status() -> dict[str, Any]:
        try:
            return public_review_status(
                load_json(public_request_file),
                load_json(public_catalog_file),
                reviews_file=public_reviews_file,
            )
        except DataValidationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def public_dashboard() -> HTMLResponse:
        return HTMLResponse(
            render_public_dashboard(
                get_public_status(),
                review_token=app.state.public_review_token,
            ),
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/public-comparison/status")
    def get_public_comparison_status() -> dict[str, Any]:
        return get_public_status()

    @app.post("/api/v1/public-comparison/offers/{offer_id}/review")
    def review_public_offer(
        offer_id: str,
        request: Request,
        review: ComparisonReviewRequest,
    ) -> dict[str, Any]:
        token = request.headers.get("X-ProcureGraph-Review-Token", "")
        if not secrets.compare_digest(token, app.state.public_review_token):
            raise HTTPException(
                status_code=403,
                detail="A valid dashboard review token is required",
            )
        try:
            record = record_public_review(
                load_json(public_request_file),
                load_json(public_catalog_file),
                offer_id=offer_id,
                decision=review.decision,
                information_requests=review.information_requests,
                reviews_file=public_reviews_file,
            )
        except DataValidationError as exc:
            error = str(exc)
            status_code = (
                503
                if error.startswith(
                    ("Cannot read ", "Cannot save ", "invalid review JSON")
                )
                else 409
            )
            raise HTTPException(status_code=status_code, detail=error) from exc
        return {"review": record}

    @app.post("/api/v1/comparisons/demo", status_code=201)
    def compare_demo(request: ComparisonDemoRequest) -> dict[str, Any]:
        thread_id = str(uuid4())
        with _workflow_graph(state_database, build_comparison_workflow) as graph:
            result = graph.invoke(
                {"request": request.model_dump(mode="json")},
                config=_workflow_config(thread_id),
            )
        if result.get("status") == "comparison_error":
            raise HTTPException(status_code=503, detail=result.get("error"))
        return _format_result(result, thread_id)

    @app.get("/api/v1/comparisons/{thread_id}")
    def get_comparison(thread_id: str) -> dict[str, Any]:
        with _workflow_graph(state_database, build_comparison_workflow) as graph:
            snapshot = graph.get_state(_workflow_config(thread_id))
        return _format_snapshot(snapshot, thread_id)

    @app.post("/api/v1/comparisons/{thread_id}/review")
    def review_comparison(
        thread_id: str,
        request: ComparisonReviewRequest,
    ) -> dict[str, Any]:
        config = _workflow_config(thread_id)
        with _workflow_graph(state_database, build_comparison_workflow) as graph:
            snapshot = graph.get_state(config)
            if not snapshot.values:
                raise HTTPException(status_code=404, detail="Comparison not found")
            if snapshot.values.get("status") != "pending_human_review":
                raise HTTPException(
                    status_code=409,
                    detail="Comparison is not waiting for human review",
                )
            result = graph.invoke(
                Command(resume=request.model_dump(exclude_none=True)),
                config=config,
            )
        return _format_result(result, thread_id)

    @app.post("/api/v1/workflows", status_code=201)
    def start_workflow(request: WorkflowRequest) -> dict[str, Any]:
        thread_id = str(uuid4())
        config = _workflow_config(thread_id)
        with _workflow_graph(state_database) as graph:
            result = graph.invoke(
                {
                    "request": request.model_dump(mode="json"),
                    "catalog_db": str(catalog_database),
                },
                config=config,
            )
        if result.get("status") == "catalog_error":
            raise HTTPException(status_code=503, detail=result.get("error"))
        return _format_result(result, thread_id)

    @app.get("/api/v1/workflows/{thread_id}")
    def get_workflow(thread_id: str) -> dict[str, Any]:
        with _workflow_graph(state_database) as graph:
            snapshot = graph.get_state(_workflow_config(thread_id))
        return _format_snapshot(snapshot, thread_id)

    @app.post("/api/v1/workflows/{thread_id}/review")
    def review_workflow(
        thread_id: str,
        request: ReviewRequest,
    ) -> dict[str, Any]:
        config = _workflow_config(thread_id)
        with _workflow_graph(state_database) as graph:
            snapshot = graph.get_state(config)
            if not snapshot.values:
                raise HTTPException(status_code=404, detail="Workflow not found")
            if snapshot.values.get("status") != "pending_human_review":
                raise HTTPException(
                    status_code=409,
                    detail="Workflow is not waiting for human review",
                )
            result = graph.invoke(
                Command(resume={"decision": request.decision}),
                config=config,
            )
        return _format_result(result, thread_id)

    return app


app = create_app()
