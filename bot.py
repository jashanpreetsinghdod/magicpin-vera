from __future__ import annotations

"""Deterministic, context-grounded Vera message composer."""

from typing import Any


def _get(obj: dict | None, *path: str, default: Any = None) -> Any:
    value: Any = obj or {}
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return default
        value = value[key]
    return value


def _name(merchant: dict) -> str:
    return str(_get(merchant, "identity", "owner_first_name") or _get(merchant, "identity", "name") or "there")


def _pct(value: Any) -> str:
    try:
        return f"{abs(float(value)):.0%}"
    except (TypeError, ValueError):
        return str(value)


def _offer(merchant: dict) -> str | None:
    for offer in merchant.get("offers", []) or []:
        if isinstance(offer, dict) and str(offer.get("status", "")).lower() == "active" and offer.get("title"):
            return str(offer["title"])
    return None


def compose(category: dict, merchant: dict, trigger: dict, customer: dict | None = None) -> dict:
    """Compose one deterministic message using only supplied context."""
    kind = str(trigger.get("kind", "update"))
    payload = trigger.get("payload") or {}
    scope = str(trigger.get("scope", "merchant"))
    identity = merchant.get("identity") or {}
    biz = str(identity.get("name") or _name(merchant))
    owner = _name(merchant)
    locality = identity.get("locality")
    cat = str(category.get("slug") or merchant.get("category_slug") or "business")
    voice = _get(category, "voice", "merchant", default="peer/colleague")
    if isinstance(voice, dict):
        voice = voice.get("style") or voice.get("summary") or "peer/colleague"

    if scope == "customer" and customer:
        cname = _get(customer, "identity", "name", default="there")
        prefs = customer.get("preferences") or {}
        consent = customer.get("consent") or {}
        allowed = consent.get("scope", []) or []
        reminder_opt = prefs.get("reminder_opt_in", True)
        if reminder_opt is False or (allowed and not any(x in allowed for x in ("recall_reminders", "appointment_reminders", "service_updates", "promotional_offers"))):
            body = f"{cname}, this is {biz}. We have an update related to your recent visit. If you'd like to hear more, please contact us when convenient."
            cta = "open_ended"
        else:
            slots = payload.get("available_slots") or payload.get("next_session_options") or []
            labels = [str(s.get("label")) for s in slots if isinstance(s, dict) and s.get("label")]
            if kind in ("recall_due", "appointment_tomorrow"):
                due = payload.get("due_date")
                service = str(payload.get("service_due", "your follow-up")).replace("_", " ")
                details = f" Your {service} is due" + (f" ({due})" if due else "") + "."
            elif kind in ("chronic_refill_due",):
                details = " Your refill reminder is due. Please check your prescription and contact us to confirm availability."
            elif kind in ("trial_followup", "wedding_package_followup"):
                details = " Following up on your recent visit with us."
            else:
                details = " We wanted to follow up with you."
            offer = _offer(merchant)
            offer_text = f" Current offer: {offer}." if offer and "promotional_offers" in allowed else ""
            slot_text = f" Available: {', '.join(labels[:2])}." if labels else ""
            body = f"Hi {cname}, {biz} here.{details}{slot_text}{offer_text} Reply YES if you'd like us to help arrange this, or STOP to opt out."
            cta = "YES/STOP"
        return {"body": body, "cta": cta, "send_as": "merchant_on_behalf", "suppression_key": str(trigger.get("suppression_key") or trigger.get("id") or f"{kind}:{merchant.get('merchant_id')}:{_get(customer, 'customer_id', default='customer')}"), "rationale": f"Customer-facing {kind} message grounded in the trigger and available merchant context; respects consent and avoids unsupported claims."}

    prefix = f"{owner}, "
    if kind in ("perf_dip", "seasonal_perf_dip"):
        metric = str(payload.get("metric", "performance"))
        delta = payload.get("delta_pct")
        value = f"{_pct(delta)}" if delta is not None else ""
        baseline = payload.get("vs_baseline")
        body = prefix + (f"your {metric} is down {value}" if delta is not None else f"there's a change in your {metric}") + (f" against the {baseline} baseline" if baseline is not None else "") + f" over {payload.get('window', 'the recent period')}. This looks like a useful moment to review {cat}-specific listing activity. Want me to pull the details? Reply YES or STOP."
    elif kind in ("perf_spike", "milestone_reached"):
        metric = payload.get("metric", "activity")
        val = payload.get("value_now") or payload.get("vs_baseline")
        delta = payload.get("delta_pct")
        fact = f"{val} {metric}" if val is not None else (f"{_pct(delta)} lift in {metric}" if delta is not None else f"a positive {metric} signal")
        driver = payload.get("likely_driver")
        body = prefix + f"your dashboard shows {fact}" + (f", with {driver} as a likely driver" if driver else "") + ". Worth building on while it's fresh. Want me to suggest one next step? Reply YES or STOP."
    elif kind in ("renewal_due", "winback_eligible"):
        days = payload.get("days_remaining")
        expired = payload.get("days_since_expiry")
        fact = f"your plan has {days} days remaining" if days is not None else (f"your plan expired {expired} days ago" if expired is not None else "your plan needs attention")
        amount = payload.get("renewal_amount")
        body = prefix + f"{fact}" + (f"; renewal is ₹{amount}" if amount else "") + ". I can outline the next step and what remains available on your account. Want that? Reply YES or STOP."
    elif kind in ("research_digest", "regulation_change", "cde_opportunity", "supply_alert", "category_seasonal"):
        item = payload.get("top_item_id") or payload.get("digest_item_id") or payload.get("alert_id")
        topic = payload.get("molecule") or payload.get("season") or payload.get("category") or kind.replace("_", " ")
        detail = f" ({item})" if item else ""
        if kind == "supply_alert":
            batches = payload.get("affected_batches") or []
            topic_text = f"{payload.get('molecule', 'product')} alert" + (f" affecting batches {', '.join(map(str, batches))}" if batches else "")
        else:
            topic_text = f"{topic} update"
        body = prefix + f"there's a {topic_text}{detail} relevant to your {cat} business" + (f" in {locality}" if locality else "") + ". I can share the source details and a practical next step. Want me to pull them? Reply YES or STOP."
    elif kind == "competitor_opened":
        competitor = payload.get("competitor_name")
        distance = payload.get("distance_km")
        fact = f"{competitor} opened" if competitor else "a nearby competitor opened"
        if distance is not None:
            fact += f" {distance} km away"
        offer = payload.get("their_offer")
        body = prefix + fact + (f" with {offer}" if offer else "") + (f" near {locality}" if locality else "") + f". I can help compare your current listing and active offer without changing anything. Want a quick review? Reply YES or STOP."
    elif kind == "review_theme_emerged":
        theme = str(payload.get("theme", "customer feedback")).replace("_", " ")
        count = payload.get("occurrences_30d")
        quote = payload.get("common_quote")
        body = prefix + f"one review theme to look at: {theme}" + (f", mentioned {count} times in 30 days" if count is not None else "") + (f" (example: ‘{quote}’)" if quote else "") + ". Want me to summarize the feedback and draft a response? Reply YES or STOP."
    elif kind == "curious_ask_due":
        body = prefix + f"quick question about your {cat} business: which service has been most in demand this week? Your answer will help me make the next suggestion relevant. Reply with the service, or STOP."
    elif kind in ("active_planning_intent", "trial_followup"):
        topic = payload.get("intent_topic") or payload.get("previous_focus") or "the idea you raised"
        body = prefix + f"you mentioned {str(topic).replace('_', ' ')}. I can help turn that into a practical next step using the details you share. Want me to draft it? Reply YES or STOP."
    elif kind in ("dormant_with_vera", "gbp_unverified"):
        days = payload.get("days_since_last_merchant_message")
        body = prefix + (f"it's been {days} days since we last spoke" if days is not None else "your business profile is still unverified") + ". I can walk through one useful next step for your listing. Shall I? Reply YES or STOP."
    elif kind in ("festival_upcoming", "ipl_match_today"):
        occasion = payload.get("festival") or payload.get("match") or "the upcoming occasion"
        date = payload.get("date")
        body = prefix + f"{occasion} is coming up" + (f" on {date}" if date else "") + f". If you're planning a {cat} update around it, I can draft a post using your active offer and details. Want me to? Reply YES or STOP."
    else:
        body = prefix + f"a {kind.replace('_', ' ')} update came up for your {cat} business" + (f" in {locality}" if locality else "") + ". I can pull the relevant details and suggest a next step. Want me to? Reply YES or STOP."

    # Keep a real active offer as a concrete fact where it naturally fits, without inventing one.
    rationale = f"Merchant-facing {kind} message uses the trigger's concrete facts and {cat} context in a concise peer tone ({voice}); CTA is a single low-friction action."
    return {"body": body, "cta": "YES/STOP", "send_as": "vera", "suppression_key": str(trigger.get("suppression_key") or trigger.get("id") or f"{kind}:{merchant.get('merchant_id', 'merchant')}"), "rationale": rationale}


def _load_json(path):
    import json
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def build_submission(data_dir: str, output_path: str) -> None:
    from pathlib import Path
    import json
    root = Path(data_dir)
    categories = {d["slug"]: d for d in (_load_json(p) for p in (root / "categories").glob("*.json"))}
    merchants = {d["merchant_id"]: d for d in (_load_json(p) for p in (root / "merchants").glob("*.json"))}
    customers = {d["customer_id"]: d for d in (_load_json(p) for p in (root / "customers").glob("*.json"))}
    triggers = {d["id"]: d for d in (_load_json(p) for p in (root / "triggers").glob("*.json"))}
    pairs = _load_json(root / "test_pairs.json")["pairs"]
    with open(output_path, "w", encoding="utf-8") as f:
        for pair in pairs:
            trigger = triggers[pair["trigger_id"]]
            merchant = merchants[pair["merchant_id"]]
            category = categories[merchant["category_slug"]]
            customer = customers.get(pair.get("customer_id"))
            result = {"test_id": pair["test_id"], **compose(category, merchant, trigger, customer)}
            f.write(json.dumps(result, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description="Generate the Vera challenge JSONL")
    parser.add_argument("--data", default=str(Path(__file__).parent / "dataset"))
    parser.add_argument("--output", default=str(Path(__file__).parent / "submission.jsonl"))
    args = parser.parse_args()
    build_submission(args.data, args.output)
