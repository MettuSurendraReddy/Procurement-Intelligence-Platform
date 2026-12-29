# ProcureGraph

ProcureGraph is a **local procurement-comparison prototype**. It compares
structured purchasing requirements with supplier offers, explains which
requirements are met or unknown, and supports a human review before any
decision. It does not contact suppliers or place orders.

The project includes synthetic matching and quotation-review demos. It can
also process a manually curated quotation snapshot supplied locally. It is not
a deployed or production-ready service.

## What it does

- Checks requirements such as product specifications and availability with
  deterministic rules, and shows the evidence attached to claims.
- Compares pack quantities and costs, including shipping and tax when known,
  and flags inconsistent quotation arithmetic.
- Pauses synthetic workflows for human review and saves workflow checkpoints.
- Displays curated supplier offers, quote validity, review decisions, and
  snapshot freshness in a local dashboard.
- Optionally uses LangChain and Groq to draft structured requirements from text;
  extraction requires explicit cloud-send consent and human confirmation.

## Architecture

```text
Structured request + synthetic catalog
    -> validation and deterministic matching -> LangGraph human review
                                                  -> SQLite checkpoint

Optional text request -> LangChain / Groq extraction -> human-confirmed draft
                                                        (not auto-submitted)

Structured request + manually curated public snapshot
    -> deterministic comparison -> local FastAPI dashboard -> local reviews
```

The synthetic comparison API has its own LangGraph review workflow. The
curated supplier dashboard uses the deterministic comparison and local JSON
review records directly; it is not the LangGraph demo. Neither comparison
path uses an LLM to calculate prices, make eligibility decisions, or place
orders.

| Component | Purpose |
| --- | --- |
| Python and Pydantic | Models and input validation |
| LangGraph and SQLite | Synthetic workflows, human-review pauses, and checkpoints |
| LangChain and Groq | Optional structured extraction from request text |
| FastAPI and Uvicorn | Local API, interactive docs, and dashboard |
| unittest | Automated regression tests |

## Quick start

Prerequisites: Python 3.10 or later and pip. From the project directory in
Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m procuregraph compare-demo
```

The `test` extra installs the HTTP client needed by the API tests. For runtime
only, use `pip install -e .`. No API key is needed for the comparison demos;
Groq credentials are needed only for the optional extraction command.

To explore the fictional supplier dashboard:

```powershell
.\.venv\Scripts\python.exe -m uvicorn procuregraph.api:app --host 127.0.0.1 --port 8000
```

Open [the local dashboard](http://127.0.0.1:8000/) or
[interactive API docs](http://127.0.0.1:8000/docs). Stop the server with
Ctrl+C. The dashboard displays fictional quotation data, **not** the
separate synthetic comparison workflow.

## Safety and scope

- The default catalog, dashboard quotation snapshot, and evaluation cases are
  fictional. Dashboard fixtures use the curated-source schema for testing,
  but are identified as simulations and are not real supplier data.
- This project is a software-engineering demo, not procurement or clinical
  advice. Never use its demo data to make a real purchasing decision.
- The system does not place orders, contact suppliers, or treat generated text
  as evidence.
- Hard requirements and price ceilings are checked deterministically.
- Supplier quotations are manually supplied and not independently verified;
  there is no live supplier feed or automatic quote scraping.
- The service has no network authentication. Use loopback only; do not expose
  it publicly. The dashboard review token is not user authentication.
- Review quote freshness, availability, and terms independently. Reported
  expiry and delivery timing are displayed, but are not hard eligibility
  filters in the current comparison.
- This prototype has not been validated as a production procurement tool.

## How comparison works

The matching and evaluation path intentionally uses no language model. It
validates catalog and structured request data, filters offers against every
hard requirement, sorts eligible offers by price and then lead time, and
measures results against fixed evaluation cases. The separate Groq extraction
command proposes structured fields from text but cannot bypass confirmation.

### Evidence-backed comparison demo

Run the deliberately synthetic, interview-inspired example:

```powershell
.\.venv\Scripts\python.exe -m procuregraph compare-demo
```

The report labels each requirement `met`, `failed`, or `unknown`, and includes a
source evidence reference for every known claim. An offer is eligible only
when all required fields are evidenced and satisfied; missing specifications,
minimum-order terms, or availability cannot silently qualify it. Pack prices
are normalized to EUR per 100 gloves, and the requested glove quantity is
converted to the required pack count. No actual supplier data is included.

This is a behavior demo, not an evaluation of real-world accuracy or a claim
that the comparison saves time. Interview-inspired examples are invented and
must not be treated as real offers or purchasing advice.

The same fixed offer set is available in Swagger at
`POST /api/v1/comparisons/demo`. Enter a request with the documented fields.
When eligible offers exist or required details are unknown, the workflow pauses
for a human decision. Retrieve the checkpoint using
`GET /api/v1/comparisons/{thread_id}`, then record `approve`, `reject`, or
`request_information` with `POST /api/v1/comparisons/{thread_id}/review`.
An information request must include an `information_requests` list. It is
recorded in the checkpoint only: it is not sent to or used to contact a
supplier. Approval records acceptance of the shortlist only; it does not place
an order. If nothing is eligible and no details are unresolved, the workflow
abstains without pausing.

#### Size quantities, full-order costs, and evidence links

The comparison request can optionally include `required_quantities_by_size`,
for example with the actual required quantity for each requested size. Its keys
must exactly match `required_sizes`, each quantity must be a positive integer,
and their sum must equal `required_gloves`. The app does not infer a size split.
When this breakdown is provided, pack counts are rounded separately for each
size, and availability is checked against an offer's
`available_packs_by_size` claim. If size-specific stock is not documented, that
criterion remains `unknown`.

The report includes `product_subtotal_eur` for the requested quantities.
`total_cost_eur` is shown when shipping and tax are known and any quoted
arithmetic reconciles; otherwise it remains `null` and landed cost is
`unknown`. With free shipping and both gross and net product prices, product
tax can also be estimated from their difference. Ranking uses landed cost only
when every eligible offer has a known total; otherwise it uses product subtotal
excluding shipping and taxes. The demo does not invent fees or assume a VAT
rate.

Claim evidence can use an absolute HTTP(S) URL as its `evidence` reference. The
API then exposes it as a `url` for the reviewer. The API does not fetch or verify
external documents; reviewers must confirm access and that a document supports
the claim. Synthetic references in the included demo are intentionally not
clickable product documentation.

Run the fixed synthetic regression cases:

```powershell
.\.venv\Scripts\python.exe -m procuregraph evaluate-comparison
```

The report includes case pass rate, decision accuracy, criterion-status
accuracy, and ranking accuracy against explicit expected outcomes. These
metrics describe only the authored synthetic test set; they are not estimates
of real-world performance or user time saved.

The comparison API rejects common Swagger placeholder values and requires a
positive AQL threshold. If no offer fully qualifies but at least one offer has
unresolved required information, the workflow pauses for human review rather
than silently abstaining. When all offers are known to fail a requirement, it
abstains without a review pause. Evidence references in this demo are synthetic
identifiers, not clickable supplier-document links or independently verified
claims.

## Curated supplier-quotation example

Run the fictional quotation snapshot against its example request:

```powershell
.\.venv\Scripts\python.exe -m procuregraph compare-public
```

The bundled snapshot and request contain fictional suppliers and prices. The
fixture uses the public-snapshot schema (`synthetic: false`) to exercise the
curated comparison path, and sets `synthetic_simulation: true` so the result
is correctly labelled synthetic. Evidence URLs use the reserved example domain
and do not point to real product documentation. Nothing in this demo is a
real offer or verified evidence.

To use your own local files, set both environment variables to absolute paths
before starting the CLI or server. Verify them before use; they are not sent
or verified by the application:

```powershell
$env:PROCUREGRAPH_PUBLIC_REQUEST = "C:\path\to\your-request.json"
$env:PROCUREGRAPH_PUBLIC_CATALOG = "C:\path\to\your-catalog.json"
```

In an existing local setup, point these variables to the original request and
catalog files to continue using them; the files themselves are not modified by
changing these settings. Unset the variables to return to the fictional demo.

See the current human decisions alongside offer eligibility and detect reviews
that refer to an older snapshot:

```powershell
.\.venv\Scripts\python.exe -m procuregraph review-status
```

The status command is read-only and performs no supplier communication.
It also shows a quote's reported validity period when the supplier stated one;
the through-date is calculated from the quote's received date and validity days.
The status does not independently verify the quote, and an expired or
unknown-validity offer is not automatically removed from the ranking.

The dashboard offers **approve shortlist**, **reject**, and **record
information request** actions. Each asks for browser confirmation and appends
a local review; an information request is not sent. Approval is allowed only
for an eligible offer, and recording an information request requires an offer
marked `needs_information` plus the details to request. An eligible offer may
still need manual checks beyond the comparison's configured requirements.

To refresh an existing offer from a supplier quote, create a local JSON file
with `offer_id`, `supplier`, `received_at`, a unique `quote_reference`, and a
`claims` object containing only facts stated in the quote. An optional
`validity_days` field records the supplier-stated validity period. Supported claims
include unit prices, discount, tax, shipping, size-specific availability, and
delivery terms. Values omitted from the new quote are cleared so old quote
details cannot carry forward accidentally. The importer validates the
resulting comparison, archives the previous snapshot, and increments its
version; prior reviews then appear stale. It does not parse email text, contact
suppliers, or place orders.

```powershell
.\.venv\Scripts\python.exe -m procuregraph import-public-quote `
  --input-file data\my_supplier_quote.json
```

For an existing offer, a minimal input has the following shape. Replace every
value with facts actually stated in the quotation; this example is illustrative
and does not verify a supplier's prices or stock:

```json
{
  "offer_id": "sample-offer-b",
  "supplier": "Fictional Supplier B",
  "received_at": "2025-01-02",
  "quote_reference": "example-unique-quote-reference",
  "claims": {
    "gross_price_per_pack_eur": 7.14,
    "vat_rate_percent": 19,
    "quoted_net_subtotal_eur": 600,
    "tax_eur": 114,
    "shipping_eur": 0,
    "quoted_total_eur": 714,
    "available_packs_by_size": {"M": 45, "L": 65}
  }
}
```

The importer changes the selected catalog and writes an archive. Use a copy
via `--catalog` if you do not want to modify the default snapshot. It accepts
only existing offer IDs and matching supplier names; `quote_reference` must be
unique. A refresh clears omitted quote fields, so do not import partial details
as if they were a complete quotation.

This is a manually curated point-in-time snapshot, not a live feed, a quote, or
a purchasing recommendation. Refresh and verify current prices, availability,
tax, shipping, and any volume terms with the supplier before relying on it.
`compare-public` is intentionally separate from the synthetic demo and its
regression evaluation; the SQLite ingestion path remains synthetic-only.

## Synthetic catalog workflow

The importer accepts only complete snapshots explicitly marked synthetic.
It validates the entire file before writing, applies each snapshot atomically,
keeps source/version provenance and change history, and deactivates removed
offers only when the feed declares itself complete. Re-importing the current
unchanged snapshot is a no-op.

```powershell
.\.venv\Scripts\python.exe -m procuregraph ingest --source-file data\catalog.json
.\.venv\Scripts\python.exe -m procuregraph match --request data\request.example.json --db data\procuregraph.sqlite3
.\.venv\Scripts\python.exe -m procuregraph run --request data\request.example.json
```

`run` pauses for manual review when it finds eligible offers. Copy its
`thread_id`, inspect the evidence, then resume explicitly:

```powershell
.\.venv\Scripts\python.exe -m procuregraph review --thread-id "YOUR_THREAD_ID" --decision reject
```

The review decision only records approval or rejection of the recommendation.
It never places an order or contacts a supplier. Checkpoint state is stored in
`data/workflow.sqlite3`.

For a direct deterministic match or the baseline evaluation:

```powershell
.\.venv\Scripts\python.exe -m procuregraph match --request data\request.example.json
.\.venv\Scripts\python.exe -m procuregraph evaluate
```

## Optional: extract structured fields from text

The Groq adapter reads `GROQ_API_KEY` and `GROQ_MODEL` from environment
variables. Choose a model enabled for your Groq account. The text file is sent
to Groq only when you explicitly pass `--allow-cloud-send`; do not include
confidential patient, supplier, or company data. Review the extracted exact
quotes and candidate request before using it. Missing or unsupported facts
block the candidate request.

Set both environment variables in the current PowerShell session, using your
own key and a model available to your Groq account. Do not commit credentials:

```powershell
$env:GROQ_API_KEY = "<your Groq API key>"
$env:GROQ_MODEL = "<your Groq model>"
```

```powershell
.\.venv\Scripts\python.exe -m procuregraph extract --input-file data\request-text.example.txt --allow-cloud-send
```

This command returns a draft for human confirmation; it does not start the
matching workflow automatically.

## Local API and dashboard

Start the service on loopback only:

```powershell
.\.venv\Scripts\python.exe -m uvicorn procuregraph.api:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/` for the public supplier review dashboard, or
`http://127.0.0.1:8000/docs` for the interactive API. The dashboard shows the
comparison, evidence, quote validity, and review freshness. Its approve,
reject, and request-information controls require an explicit confirmation and
record only a local human decision; they never contact suppliers or place
orders. Keep the service on loopback; it has no authentication for network
access. Stop it with Ctrl+C when finished.

| Route | Purpose |
| --- | --- |
| `GET /health` | Service and synthetic catalog readiness |
| `GET /api/v1/public-comparison/status` | Current curated comparison and review status |
| `POST /api/v1/public-comparison/offers/{offer_id}/review` | Record a local public-offer review using the dashboard token |
| `POST /api/v1/comparisons/demo` | Start the synthetic comparison workflow |
| `GET /api/v1/comparisons/{thread_id}` | Retrieve a synthetic comparison checkpoint |
| `POST /api/v1/comparisons/{thread_id}/review` | Resume a paused synthetic comparison |
| `POST /api/v1/workflows` | Start a synthetic catalog matching workflow |
| `GET /api/v1/workflows/{thread_id}` | Retrieve a matching workflow checkpoint |
| `POST /api/v1/workflows/{thread_id}/review` | Resume a paused matching workflow |

Interactive docs show the required request schemas. The public review token
protects the dashboard action from cross-site requests, but is not login,
authorization, or a substitute for keeping the service local.

## Project layout and data

```text
procuregraph/
  api.py, dashboard.py             Local API and supplier dashboard
  comparison.py, matching.py       Deterministic comparison and matching
  workflow.py                      LangGraph synthetic catalog workflow
  comparison_workflow.py           LangGraph synthetic comparison workflow
  request_extraction.py            Optional LangChain/Groq extraction
  ingestion.py                     Synthetic catalog ingestion
  public_quote_import.py           Manual structured quote refresh
  public_review.py                 Local review records and status
data/
  *.example.json, catalog.json     Example requests and synthetic catalog
  public_request.demo.json         Fictional dashboard request
  public_snapshot.demo.json        Fictional quotation snapshot
tests/                             Unit and API tests
pyproject.toml                     Package and dependency configuration
```

Catalog and workflow SQLite databases are created locally under `data/` by
the relevant workflows. Public-offer reviews are stored separately as JSON;
importing a new quote updates the selected snapshot and archives its previous
version. A review on an earlier snapshot is marked stale, not automatically
re-approved. Use a copy when experimenting to avoid overwriting the bundled
demo.

**Before sharing or publishing:** inspect the curated snapshot, archived
snapshots, review records, screenshots, and other data for private or
supplier-provided information. `.gitignore` excludes data under `data/`
except the named demo files, but does not protect private files elsewhere.
Use synthetic data for public demos and do not publish credentials.

## Tests and evaluation

After installing the test extra, run:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m procuregraph evaluate
.\.venv\Scripts\python.exe -m procuregraph evaluate-comparison
```

The evaluation commands use authored synthetic cases. Their reported results
do not establish real-world accuracy, measured time savings, or production
readiness. API tests use a local test client; no server or Groq key is needed.

## Current status and limitations

This is a working local prototype, not a production deployment. Supplier
quotation updates are manual, historical evidence can become stale, and
reviews are not purchasing approvals. Broader procurement-user validation and
measured task-time studies remain future work; the current interview evidence
comes from one self-reported workflow.

Future deployment would require further engineering, including authentication,
appropriate data handling, and security review. No claims of clinical
suitability, procurement savings, or supplier reliability are made.
