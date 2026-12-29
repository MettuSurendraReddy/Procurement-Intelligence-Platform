import argparse
import json
import os
import sqlite3
from dataclasses import asdict
from pathlib import Path
from typing import Any
from uuid import uuid4

from .catalog import load_catalog, load_json
from .comparison import compare_offers, compare_public_offers
from .comparison_evaluation import evaluate_comparison_cases
from .evaluation import evaluate_cases
from .ingestion import ingest_snapshot, load_active_offers
from .models import DataValidationError, Request
from .matching import find_matches
from .public_review import public_review_status, record_public_review
from .public_quote_import import import_public_quote
from .request_extraction import create_groq_model, extract_request
from .workflow import build_workflow


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CATALOG = PROJECT_ROOT / "data" / "catalog.json"
DEFAULT_CASES = PROJECT_ROOT / "data" / "evaluation_cases.json"
DEFAULT_DATABASE = PROJECT_ROOT / "data" / "procuregraph.sqlite3"
DEFAULT_WORKFLOW_DATABASE = PROJECT_ROOT / "data" / "workflow.sqlite3"
DEFAULT_COMPARISON_REQUEST = PROJECT_ROOT / "data" / "comparison_request.example.json"
DEFAULT_COMPARISON_OFFERS = PROJECT_ROOT / "data" / "comparison_offers.example.json"
DEFAULT_COMPARISON_CASES = PROJECT_ROOT / "data" / "comparison_evaluation_cases.json"
DEFAULT_PUBLIC_COMPARISON_REQUEST = Path(
    os.environ.get(
        "PROCUREGRAPH_PUBLIC_REQUEST",
        str(PROJECT_ROOT / "data" / "public_request.demo.json"),
    )
)
DEFAULT_PUBLIC_COMPARISON_CATALOG = Path(
    os.environ.get(
        "PROCUREGRAPH_PUBLIC_CATALOG",
        str(PROJECT_ROOT / "data" / "public_snapshot.demo.json"),
    )
)
DEFAULT_PUBLIC_REVIEWS = PROJECT_ROOT / "data" / "public_supplier_reviews.json"
MAX_REQUEST_TEXT_BYTES = 16_384


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="procuregraph")
    subparsers = parser.add_subparsers(dest="command", required=True)

    evaluate = subparsers.add_parser("evaluate", help="run the fixed baseline evaluation")
    evaluate.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    evaluate.add_argument("--cases", type=Path, default=DEFAULT_CASES)

    compare_demo = subparsers.add_parser(
        "compare-demo",
        help="run the synthetic evidence-backed glove comparison demo",
    )
    compare_demo.add_argument(
        "--request",
        type=Path,
        default=DEFAULT_COMPARISON_REQUEST,
    )
    compare_demo.add_argument(
        "--offers",
        type=Path,
        default=DEFAULT_COMPARISON_OFFERS,
    )

    compare_public = subparsers.add_parser(
        "compare-public",
        help="compare a request with a curated public-source snapshot",
    )
    compare_public.add_argument(
        "--request",
        type=Path,
        default=DEFAULT_PUBLIC_COMPARISON_REQUEST,
    )
    compare_public.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_PUBLIC_COMPARISON_CATALOG,
    )

    import_quote = subparsers.add_parser(
        "import-public-quote",
        help="refresh an existing public offer from a local structured quote",
    )
    import_quote.add_argument("--input-file", type=Path, required=True)
    import_quote.add_argument(
        "--request",
        type=Path,
        default=DEFAULT_PUBLIC_COMPARISON_REQUEST,
    )
    import_quote.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_PUBLIC_COMPARISON_CATALOG,
    )

    review_public = subparsers.add_parser(
        "review-public",
        help="record a human decision for a curated public-source offer",
    )
    review_public.add_argument("--offer-id", required=True)
    review_public.add_argument(
        "--decision",
        choices=("approve", "reject", "request_information"),
        required=True,
    )
    review_public.add_argument(
        "--information-request",
        action="append",
        dest="information_requests",
    )
    review_public.add_argument(
        "--request",
        type=Path,
        default=DEFAULT_PUBLIC_COMPARISON_REQUEST,
    )
    review_public.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_PUBLIC_COMPARISON_CATALOG,
    )
    review_public.add_argument(
        "--reviews-file",
        type=Path,
        default=DEFAULT_PUBLIC_REVIEWS,
    )

    review_status = subparsers.add_parser(
        "review-status",
        help="show current public-offer decisions and flag stale reviews",
    )
    review_status.add_argument(
        "--request",
        type=Path,
        default=DEFAULT_PUBLIC_COMPARISON_REQUEST,
    )
    review_status.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_PUBLIC_COMPARISON_CATALOG,
    )
    review_status.add_argument(
        "--reviews-file",
        type=Path,
        default=DEFAULT_PUBLIC_REVIEWS,
    )

    evaluate_comparison = subparsers.add_parser(
        "evaluate-comparison",
        help="run the fixed synthetic comparison regression cases",
    )
    evaluate_comparison.add_argument(
        "--request",
        type=Path,
        default=DEFAULT_COMPARISON_REQUEST,
    )
    evaluate_comparison.add_argument(
        "--offers",
        type=Path,
        default=DEFAULT_COMPARISON_OFFERS,
    )
    evaluate_comparison.add_argument(
        "--cases",
        type=Path,
        default=DEFAULT_COMPARISON_CASES,
    )

    ingest = subparsers.add_parser("ingest", help="validate and import a complete synthetic catalog snapshot")
    ingest.add_argument("--source-file", type=Path, required=True)
    ingest.add_argument("--db", type=Path, default=DEFAULT_DATABASE)

    extract = subparsers.add_parser(
        "extract",
        help="extract a structured request from a text file using Groq",
    )
    extract.add_argument("--input-file", type=Path, required=True)
    extract.add_argument(
        "--allow-cloud-send",
        action="store_true",
        help="confirm the input text may be sent to Groq for extraction",
    )

    run = subparsers.add_parser("run", help="run a checkpointed match workflow")
    run.add_argument("--request", type=Path, required=True)
    run.add_argument("--catalog-db", type=Path, default=DEFAULT_DATABASE)
    run.add_argument("--state-db", type=Path, default=DEFAULT_WORKFLOW_DATABASE)

    review = subparsers.add_parser("review", help="resume a paused workflow with a human decision")
    review.add_argument("--thread-id", required=True)
    review.add_argument("--decision", choices=("approve", "reject"), required=True)
    review.add_argument("--state-db", type=Path, default=DEFAULT_WORKFLOW_DATABASE)

    match = subparsers.add_parser("match", help="compare one structured request")
    match.add_argument("--request", type=Path, required=True)
    match_source = match.add_mutually_exclusive_group()
    match_source.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    match_source.add_argument("--db", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "ingest":
            result = ingest_snapshot(args.source_file, args.db)
            print(json.dumps(asdict(result), indent=2))
            return 0

        if args.command == "extract":
            if not args.allow_cloud_send:
                raise DataValidationError(
                    "request text is sent to Groq; pass --allow-cloud-send only after reviewing the file"
                )
            if args.input_file.stat().st_size > MAX_REQUEST_TEXT_BYTES:
                raise DataValidationError(
                    f"request text exceeds the {MAX_REQUEST_TEXT_BYTES}-byte limit"
                )
            request_text = args.input_file.read_text(encoding="utf-8")
            model = create_groq_model(os.environ)
            result = extract_request(request_text, model)
            print(json.dumps(asdict(result), indent=2))
            return 0

        if args.command == "compare-demo":
            report = compare_offers(
                load_json(args.request),
                load_json(args.offers),
            )
            print(json.dumps(report, indent=2))
            return 0

        if args.command == "compare-public":
            report = compare_public_offers(
                load_json(args.request),
                load_json(args.catalog),
            )
            print(json.dumps(report, indent=2))
            return 0

        if args.command == "import-public-quote":
            result = import_public_quote(
                load_json(args.request),
                load_json(args.input_file),
                catalog_file=args.catalog,
            )
            print(json.dumps(result, indent=2))
            return 0

        if args.command == "review-public":
            record = record_public_review(
                load_json(args.request),
                load_json(args.catalog),
                offer_id=args.offer_id,
                decision=args.decision,
                reviews_file=args.reviews_file,
                information_requests=args.information_requests,
            )
            print(
                json.dumps(
                    {
                        "review": record,
                        "reviews_file": str(args.reviews_file),
                    },
                    indent=2,
                )
            )
            return 0

        if args.command == "review-status":
            report = public_review_status(
                load_json(args.request),
                load_json(args.catalog),
                reviews_file=args.reviews_file,
            )
            print(json.dumps(report, indent=2))
            return 0

        if args.command == "evaluate-comparison":
            raw_cases = load_json(args.cases)
            if not isinstance(raw_cases, dict) or raw_cases.get("synthetic") is not True:
                raise DataValidationError(
                    "comparison evaluation cases must be explicitly marked synthetic"
                )
            report = evaluate_comparison_cases(
                load_json(args.request),
                load_json(args.offers),
                raw_cases.get("cases"),
            )
            print(json.dumps(report, indent=2))
            return 0

        if args.command in {"run", "review"}:
            return _run_workflow(args)

        if args.command == "match" and args.db:
            offers = load_active_offers(args.db)
        else:
            synthetic, offers = load_catalog(args.catalog)
            if not synthetic:
                raise DataValidationError(
                    "this milestone only accepts synthetic catalogs; real procurement data is out of scope"
                )

        if args.command == "evaluate":
            raw_cases = load_json(args.cases)
            if not isinstance(raw_cases, dict) or raw_cases.get("synthetic") is not True:
                raise DataValidationError("evaluation cases must be explicitly marked synthetic")
            cases = raw_cases.get("cases")
            if not isinstance(cases, list):
                raise DataValidationError("evaluation cases.cases must be a list")
            report = evaluate_cases(offers, cases)
            print(json.dumps(asdict(report), indent=2))
            return 0

        raw_request = load_json(args.request)
        request = Request.from_dict(raw_request)
        result = find_matches(request, offers)
        print(
            json.dumps(
                {
                    "request_id": result.request_id,
                    "abstained": result.abstained,
                    "offers": [
                        {
                            "offer_id": offer.offer_id,
                            "source_id": offer.source_id,
                            "supplier": offer.supplier,
                            "product_name": offer.product_name,
                            "unit_price_eur": str(offer.unit_price_eur),
                            "lead_time_days": offer.lead_time_days,
                            "source": offer.source,
                        }
                        for offer in result.offers
                    ],
                },
                indent=2,
            )
        )
        return 0
    except DataValidationError as exc:
        print(f"Error: {exc}")
        return 2
    except (OSError, sqlite3.Error) as exc:
        print(f"Storage error: {exc}")
        return 2


def _run_workflow(args: argparse.Namespace) -> int:
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.types import Command

    args.state_db.parent.mkdir(parents=True, exist_ok=True)
    with SqliteSaver.from_conn_string(str(args.state_db)) as checkpointer:
        graph = build_workflow(checkpointer)
        if args.command == "run":
            request = load_json(args.request)
            thread_id = str(uuid4())
            config = {"configurable": {"thread_id": thread_id}}
            result = graph.invoke(
                {"request": request, "catalog_db": str(args.catalog_db)},
                config=config,
            )
            return _print_workflow_result(result, thread_id)

        config = {"configurable": {"thread_id": args.thread_id}}
        snapshot = graph.get_state(config)
        if not snapshot.values or snapshot.values.get("status") != "pending_human_review":
            raise DataValidationError(
                f"workflow {args.thread_id} is not waiting for human review"
            )
        result = graph.invoke(
            Command(resume={"decision": args.decision}),
            config=config,
        )
        return _print_workflow_result(result, args.thread_id)


def _print_workflow_result(result: dict[str, Any], thread_id: str) -> int:
    output = dict(result)
    interruptions = output.pop("__interrupt__", ())
    if interruptions:
        output["interrupt"] = [
            item.value if hasattr(item, "value") else str(item)
            for item in interruptions
        ]
    output["thread_id"] = thread_id
    print(json.dumps(output, indent=2))
    return 0
