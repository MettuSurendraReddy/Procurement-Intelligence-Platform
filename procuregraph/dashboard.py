import html
import json
from typing import Any


_DECISIONS = {
    "eligible": ("Eligible for review", "good"),
    "needs_information": ("Needs information", "warn"),
    "ineligible": ("Ineligible", "bad"),
}
_FRESHNESS = {
    "current": ("Matches current snapshot", "good"),
    "stale": ("Stale — review again", "warn"),
    "not_reviewed": ("Not reviewed", "muted"),
}
_HUMAN_DECISIONS = {
    "approve": "Approved for shortlist",
    "reject": "Rejected",
    "request_information": "Information request recorded",
}
_QUOTE_VALIDITY = {
    "valid": ("Reported valid", "good"),
    "expired": ("Past reported expiry", "bad"),
    "unknown": ("Not stated", "muted"),
}


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _money(value: Any) -> str:
    return f"€{_escape(value)}" if value is not None else "Unknown"


def _size_map(value: Any) -> str:
    if not isinstance(value, dict) or not value:
        return "Unknown"
    return ", ".join(
        f"{_escape(size)}: {_escape(quantity)} packs"
        for size, quantity in value.items()
    )


def render_public_dashboard(
    status: dict[str, Any],
    *,
    review_token: str,
) -> str:
    cards = []
    for offer in status["offers"]:
        decision, decision_style = _DECISIONS.get(
            offer["comparison_decision"],
            ("Unknown", "muted"),
        )
        freshness, freshness_style = _FRESHNESS.get(
            offer["review_freshness"],
            ("Unknown", "muted"),
        )
        quote_validity, quote_validity_style = _QUOTE_VALIDITY.get(
            offer["quote_validity_status"],
            ("Unknown", "muted"),
        )
        if offer["quote_valid_through_date"] is not None:
            quote_validity += (
                f" through {offer['quote_valid_through_date']} "
                f"({offer['quote_days_remaining']} days remaining)"
            )
        human_decision = _HUMAN_DECISIONS.get(
            offer["human_decision"],
            "No review decision recorded",
        )
        requests = offer["information_requests"]
        request_html = ""
        if isinstance(requests, list) and requests:
            request_items = "".join(
                f"<li>{_escape(item)}</li>" for item in requests
            )
            request_html = (
                "<h3>Recorded information requests</h3>"
                f"<ul>{request_items}</ul>"
                "<p class=\"muted\">These requests were recorded locally; "
                "they were not sent to the supplier.</p>"
            )

        evidence_items = []
        for item in offer["evidence"]:
            label = (
                f"{item['requirement']}: {item['reference']}"
            )
            if item.get("url"):
                evidence_items.append(
                    "<li><a href=\""
                    + _escape(item["url"])
                    + "\" target=\"_blank\" rel=\"noopener noreferrer\">"
                    + _escape(label)
                    + "</a></li>"
                )
            else:
                evidence_items.append(f"<li>{_escape(label)}</li>")
        evidence_html = (
            "<details><summary>Evidence references</summary><ul>"
            + "".join(evidence_items)
            + "</ul></details>"
        )
        prior_requests = (
            "\n".join(str(item) for item in requests)
            if isinstance(requests, list)
            else ""
        )
        approve_disabled = (
            "disabled" if offer["comparison_decision"] != "eligible" else ""
        )
        information_disabled = (
            "disabled"
            if offer["comparison_decision"] != "needs_information"
            else ""
        )
        review_controls = f"""
          <section class="review-controls" data-offer-id="{_escape(offer["offer_id"])}">
            <h3>Record a human review</h3>
            <p class="muted-text">Each decision requires confirmation and is saved locally only.</p>
            <label for="info-{_escape(offer["offer_id"])}">Information requests (one per line)</label>
            <textarea id="info-{_escape(offer["offer_id"])}" rows="3">{_escape(prior_requests)}</textarea>
            <div class="buttons">
              <button type="button" class="review-action" data-decision="approve" {approve_disabled}>Approve shortlist</button>
              <button type="button" class="review-action secondary" data-decision="reject">Reject</button>
              <button type="button" class="review-action secondary" data-decision="request_information" {information_disabled}>Record information request</button>
            </div>
            <p class="review-result" aria-live="polite"></p>
          </section>
        """

        arithmetic = offer["quote_arithmetic"]
        arithmetic_html = ""
        if arithmetic:
            arithmetic_json = json.dumps(arithmetic, indent=2, ensure_ascii=False)
            arithmetic_html = (
                "<details><summary>Quote arithmetic details</summary><pre>"
                + _escape(arithmetic_json)
                + "</pre></details>"
            )
        delivery = (
            f"M/L dispatch: {_size_map(offer['dispatch_working_days_by_size'])}; "
            f"complete delivery: "
            f"{_escape(offer['complete_delivery_working_days'])} working days"
            if offer["complete_delivery_working_days"] is not None
            else "Delivery timing: Unknown"
        )
        card = f"""
        <article class="card">
          <div class="card-heading">
            <div>
              <p class="eyebrow">{_escape(offer["supplier"])}</p>
              <h2>{_escape(offer["product_name"])}</h2>
            </div>
            <span class="badge {decision_style}">{decision}</span>
          </div>
          <p class="review">
            Human review: <strong>{_escape(human_decision)}</strong>
            <span class="badge {freshness_style}">{_escape(freshness)}</span>
          </p>
          <div class="facts">
            <p><span>Requested packs</span>{_size_map(offer["packs_needed_by_size"])}</p>
            <p><span>Reported available</span>{_size_map(offer["available_packs_by_size"])}</p>
            <p><span>Product subtotal (net)</span>{_money(offer["product_subtotal_eur"])}</p>
            <p><span>Supplier-quoted total</span>{_money(offer["quoted_total_eur"])}</p>
            <p><span>Comparable landed total</span>{_money(offer["total_cost_eur"])}</p>
            <p><span>Quote validity (reported)</span><span class="badge {quote_validity_style}">{_escape(quote_validity)}</span></p>
            <p><span>Delivery</span>{delivery}</p>
            <p><span>Quote arithmetic</span>{_escape(offer["quote_arithmetic_status"] or "Not applicable")}</p>
            <p><span>Communication</span>{_escape(offer["communication_status"] or "None recorded")}</p>
            <p><span>Order</span>{_escape(offer["order_status"] or "None recorded")}</p>
          </div>
          {request_html}
          {arithmetic_html}
          {evidence_html}
        </article>
        """
        cards.append(card)

    simulation_notice = (
        '<p class="notice"><strong>Fictional demo data.</strong> '
        'These are not real supplier quotes.</p>'
        if status["synthetic_data"]
        else ""
    )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="review-token" content="{_escape(review_token)}">
  <title>ProcureGraph — Supplier review</title>
  <style>
    :root {{ color-scheme: light; font-family: Segoe UI, Arial, sans-serif; color: #17212b; background: #f3f6f8; }}
    body {{ margin: 0; }}
    main {{ max-width: 1080px; margin: 0 auto; padding: 32px 20px 56px; }}
    h1 {{ margin: 0 0 8px; font-size: 30px; }}
    h2 {{ margin: 4px 0 0; font-size: 20px; }}
    h3 {{ font-size: 15px; }}
    .topline {{ color: #526170; margin: 0 0 20px; }}
    .notice {{ border-left: 4px solid #d97706; background: #fff7e6; padding: 12px 16px; border-radius: 6px; }}
    .cards {{ display: grid; gap: 18px; margin-top: 22px; }}
    .card {{ background: white; border: 1px solid #d9e1e7; border-radius: 10px; padding: 20px; box-shadow: 0 2px 6px #17212b0d; }}
    .card-heading {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 14px; }}
    .eyebrow {{ margin: 0; color: #526170; font-size: 13px; font-weight: 700; text-transform: uppercase; letter-spacing: .06em; }}
    .badge {{ display: inline-block; border-radius: 999px; padding: 5px 10px; font-size: 12px; font-weight: 700; white-space: nowrap; }}
    .good {{ background: #e6f4ea; color: #17653a; }}
    .warn {{ background: #fff1d6; color: #805100; }}
    .bad {{ background: #fde8e7; color: #9c2520; }}
    .muted {{ background: #eef2f5; color: #526170; }}
    .review {{ display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin: 18px 0; }}
    .facts {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; }}
    .facts p {{ margin: 0; padding: 12px; background: #f7f9fa; border-radius: 6px; }}
    .facts span {{ display: block; color: #526170; font-size: 12px; margin-bottom: 5px; }}
    details {{ margin-top: 16px; }}
    summary {{ cursor: pointer; font-weight: 600; }}
    li {{ margin: 6px 0; overflow-wrap: anywhere; }}
    a {{ color: #145a86; }}
    pre {{ white-space: pre-wrap; overflow-wrap: anywhere; background: #f7f9fa; padding: 12px; border-radius: 6px; }}
    .muted-text {{ color: #526170; font-size: 13px; }}
    .review-controls {{ border-top: 1px solid #d9e1e7; margin-top: 18px; padding-top: 12px; }}
    label {{ display: block; font-size: 13px; font-weight: 600; margin: 10px 0 6px; }}
    textarea {{ box-sizing: border-box; width: 100%; max-width: 720px; padding: 9px; border: 1px solid #9aa8b3; border-radius: 6px; font: inherit; }}
    .buttons {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }}
    button {{ border: 0; border-radius: 6px; padding: 9px 13px; background: #17653a; color: white; font: inherit; font-weight: 600; cursor: pointer; }}
    button.secondary {{ background: #e8edf1; color: #17212b; }}
    button:disabled {{ opacity: .48; cursor: not-allowed; }}
    button:focus-visible, textarea:focus-visible {{ outline: 3px solid #4d9ed1; outline-offset: 2px; }}
    .review-result {{ min-height: 1.2em; }}
    @media (max-width: 520px) {{ main {{ padding: 22px 12px 40px; }} .card {{ padding: 15px; }} }}
  </style>
</head>
<body>
  <main>
    <h1>Supplier review</h1>
    <p class="topline">Request {_escape(status["request_id"])} · Snapshot {_escape(status["source_snapshot_version"])}</p>
    {simulation_notice}
    <p class="notice"><strong>Human-controlled dashboard.</strong> Every review action requires confirmation and is recorded locally. Nothing is sent and no order is placed.</p>
    <section class="cards">{"".join(cards)}</section>
    <p class="muted-text">Offer evidence and quote details are point-in-time claims. Confirm current terms before purchase.</p>
  </main>
  <script>
    const reviewToken = document.querySelector('meta[name="review-token"]').content;
    const confirmationText = {{
      approve: "Approve this offer for the shortlist only? This does not place an order.",
      reject: "Record rejection of this offer? No supplier will be contacted.",
      request_information: "Record these information requests locally? Nothing will be sent."
    }};
    document.querySelectorAll(".review-action").forEach((button) => {{
      button.addEventListener("click", async () => {{
        const controls = button.closest(".review-controls");
        const decision = button.dataset.decision;
        const result = controls.querySelector(".review-result");
        const body = {{ decision }};
        if (decision === "request_information") {{
          body.information_requests = controls.querySelector("textarea").value
            .split(/\\r?\\n/)
            .map((item) => item.trim())
            .filter(Boolean);
          if (body.information_requests.length === 0) {{
            result.textContent = "Enter at least one information request.";
            return;
          }}
        }}
        if (!window.confirm(confirmationText[decision])) return;

        button.disabled = true;
        result.textContent = "Saving review decision...";
        try {{
          const response = await fetch(
            "/api/v1/public-comparison/offers/"
              + encodeURIComponent(controls.dataset.offerId)
              + "/review",
            {{
              method: "POST",
              headers: {{
                "Content-Type": "application/json",
                "X-ProcureGraph-Review-Token": reviewToken
              }},
              body: JSON.stringify(body)
            }}
          );
          const payload = await response.json();
          if (!response.ok) throw new Error(payload.detail || "Could not save review.");
          window.location.reload();
        }} catch (error) {{
          result.textContent = error.message;
          button.disabled = false;
        }}
      }});
    }});
  </script>
</body>
</html>"""
