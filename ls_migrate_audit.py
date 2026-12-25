#!/usr/bin/env python3
"""Lemon Squeezy migration readiness audit (zero dependencies, Python 3.10+).

Reads exported Lemon Squeezy subscriptions, license keys and products/variants
(JSON:API responses, plain JSON arrays, webhook envelopes, or CSV exports) and
writes a migration readiness report as Markdown and/or JSON.

Lemon Squeezy stops processing payments on 2027-03-31.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

__version__ = "1.0.0"

TOOL_NAME = "ls-migrate-audit"
SHUTDOWN_DATE = date(2027, 3, 31)
SERVICE_URL = "https://marginlumen.com/migrate/lemon-squeezy/"
SUPPORT_EMAIL = "support@marginlumen.com"

# Subscription statuses that still bill or still grant access on Lemon Squeezy.
LIVE_SUB_STATUSES = {"active", "on_trial", "paused", "past_due", "unpaid", "cancelled"}
KNOWN_SUB_STATUSES = LIVE_SUB_STATUSES | {"expired"}

SOURCES = (
    {
        "label": "Lemon Squeezy wind-down announcement (2026-11-16)",
        "url": "https://www.lemonsqueezy.com/blog/saying-goodbye-to-lemon-squeezy",
    },
    {
        "label": "Lemon Squeezy wind-down FAQ",
        "url": "https://docs.lemonsqueezy.com/migration/faq",
    },
    {
        "label": "Lemon Squeezy vs Stripe Managed Payments comparison (license keys not included in Managed Payments)",
        "url": "https://docs.lemonsqueezy.com/migration/comparison",
    },
    {
        "label": "Paddle: data and workflow mapping from Lemon Squeezy",
        "url": "https://developer.paddle.com/migrate/other-platforms/lemon-squeezy/data-and-workflow-mapping",
    },
    {
        "label": "Dodo Payments: Migrate to Dodo (license keys supported, subscriptions not)",
        "url": "https://docs.dodopayments.com/migrate-to-dodo",
    },
    {
        "label": "Creem: Migrate from Lemon Squeezy",
        "url": "https://docs.creem.io/getting-started/migrate/lemon-squeezy",
    },
)

# Lemon Squeezy event -> (normalized internal event, Paddle Billing equivalent, Dodo Payments equivalent)
WEBHOOK_MAP: dict[str, tuple[str, str, str]] = {
    "order_created": ("order.paid", "transaction.completed", "payment.succeeded"),
    "order_refunded": ("order.refunded", "adjustment.created (action=refund)", "refund.succeeded"),
    "subscription_created": ("subscription.created", "subscription.created", "subscription.active"),
    "subscription_updated": ("subscription.updated", "subscription.updated", "subscription.updated"),
    "subscription_cancelled": (
        "subscription.cancel_scheduled",
        "subscription.updated (scheduled_change.action=cancel)",
        "subscription.cancelled",
    ),
    "subscription_resumed": ("subscription.resumed", "subscription.updated (scheduled_change=null)", "subscription.reactivated"),
    "subscription_expired": ("subscription.ended", "subscription.canceled", "subscription.expired"),
    "subscription_paused": ("subscription.paused", "subscription.paused", "subscription.paused"),
    "subscription_unpaused": ("subscription.unpaused", "subscription.resumed", "subscription.unpaused"),
    "subscription_plan_changed": ("subscription.plan_changed", "subscription.updated", "subscription.plan_changed"),
    "subscription_payment_success": ("subscription.renewed", "transaction.completed (origin=subscription_recurring)", "subscription.renewed"),
    "subscription_payment_failed": ("subscription.payment_failed", "transaction.payment_failed", "subscription.on_hold"),
    "subscription_payment_refunded": ("subscription.payment_refunded", "adjustment.created (action=refund)", "refund.succeeded"),
    "license_key_created": ("license.issued", "transaction.completed (issue the key in your own app)", "license_key.created"),
    "license_key_updated": ("license.updated", "no Paddle equivalent (your licensing app)", "no documented Dodo equivalent (your licensing app)"),
}

DEFAULT_EVENTS_BASE = ["order_created", "order_refunded"]
DEFAULT_EVENTS_SUBS = [
    "subscription_created",
    "subscription_updated",
    "subscription_cancelled",
    "subscription_expired",
    "subscription_payment_success",
    "subscription_payment_failed",
]
DEFAULT_EVENTS_KEYS = ["license_key_created", "license_key_updated"]


class InputError(Exception):
    """Raised for unreadable or unrecognised input files."""


def _norm_key(name: str) -> str:
    return str(name).strip().lower().replace(" ", "_").replace("-", "_")


def _flatten(record: Any) -> dict[str, Any]:
    """Turn a JSON:API resource, or a plain dict, into a flat dict of attributes."""
    if not isinstance(record, dict):
        raise InputError("record is not an object")
    out: dict[str, Any] = {}
    attrs = record.get("attributes")
    if isinstance(attrs, dict):
        out.update({_norm_key(k): v for k, v in attrs.items()})
        if "id" in record:
            out.setdefault("id", record["id"])
        if "type" in record:
            out["_type"] = record["type"]
    else:
        out.update({_norm_key(k): v for k, v in record.items()})
    return out


def _records_from_json(doc: Any) -> list[dict[str, Any]]:
    if isinstance(doc, list):
        return [_flatten(r) for r in doc]
    if isinstance(doc, dict):
        if "data" in doc:
            data = doc["data"]
            if isinstance(data, list):
                return [_flatten(r) for r in data]
            if isinstance(data, dict):
                rec = _flatten(data)
                meta = doc.get("meta")
                if isinstance(meta, dict) and meta.get("event_name"):
                    rec["_event_name"] = meta["event_name"]
                return [rec]
            if data is None:
                return []
        if any(isinstance(v, dict) for v in doc.values()) and not any(
            k in doc for k in ("status", "key", "product_id", "variant_id", "name")
        ):
            recs = []
            for k, v in doc.items():
                if isinstance(v, dict):
                    r = _flatten(v)
                    r.setdefault("id", k)
                    recs.append(r)
            return recs
        return [_flatten(doc)]
    raise InputError("JSON root must be an object or array")


def _records_from_csv(text: str) -> list[dict[str, Any]]:
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    rows = []
    for row in reader:
        rows.append({_norm_key(k): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k is not None})
    return rows


def load_file(path: Path) -> list[dict[str, Any]]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise InputError("cannot read " + path.name + ": " + str(exc.strerror)) from exc
    except UnicodeDecodeError as exc:
        raise InputError(path.name + " is not UTF-8 text") from exc
    if not raw.strip():
        return []
    stripped = raw.lstrip()
    if path.suffix.lower() == ".json" or stripped[:1] in "[":
        try:
            return _records_from_json(json.loads(raw))
        except json.JSONDecodeError as exc:
            raise InputError(path.name + " is not valid JSON: " + exc.msg + " (line " + str(exc.lineno) + ")") from exc
    if stripped[:1] == "{":
        try:
            return _records_from_json(json.loads(raw))
        except json.JSONDecodeError as exc:
            raise InputError(path.name + " is not valid JSON: " + exc.msg + " (line " + str(exc.lineno) + ")") from exc
    return _records_from_csv(raw)


def classify(records: list[dict[str, Any]], path: Path, forced: str | None = None) -> str:
    """Return 'subscriptions', 'license_keys', 'products' or 'unknown'."""
    if forced:
        return forced
    name = path.name.lower()
    types = {str(r.get("_type", "")).lower() for r in records}
    keys: set[str] = set()
    for r in records[:50]:
        keys.update(r.keys())
    if types & {"license-keys", "license_keys"}:
        return "license_keys"
    if "subscriptions" in types:
        return "subscriptions"
    if types & {"products", "variants"}:
        return "products"
    if "key" in keys and ({"activation_limit", "instances_count", "key_short", "activation_usage"} & keys):
        return "license_keys"
    if "license" in name or "licence" in name:
        return "license_keys"
    if {"renews_at", "ends_at", "trial_ends_at", "billing_anchor"} & keys or "subscription" in name:
        return "subscriptions"
    if {"variant_id", "variant_name"} & keys and "status" in keys and "product_name" in keys:
        return "subscriptions"
    if "product" in name or "variant" in name or {"price", "is_subscription", "interval"} & keys:
        return "products"
    return "unknown"


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "t"}
    return False


def _to_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(str(value)))
    except ValueError:
        return None


def _parse_dt(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    v = value.strip().replace("Z", "+00:00")
    for candidate in (v, v.replace(" ", "T", 1)):
        try:
            dt = datetime.fromisoformat(candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(v[:10], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _status(record: dict[str, Any]) -> str:
    return str(record.get("status") or "").strip().lower().replace(" ", "_").replace("-", "_")


def analyse_subscriptions(records: list[dict[str, Any]]) -> dict[str, Any]:
    by_status: dict[str, int] = {}
    processors: dict[str, int] = {}
    live = 0
    live_paypal = 0
    live_card = 0
    test_mode = 0
    unknown_status = 0
    variants: set[str] = set()
    for r in records:
        st = _status(r) or "unknown"
        by_status[st] = by_status.get(st, 0) + 1
        if st not in KNOWN_SUB_STATUSES:
            unknown_status += 1
        proc = str(r.get("payment_processor") or r.get("processor") or "").strip().lower()
        if proc:
            processors[proc] = processors.get(proc, 0) + 1
        if _to_bool(r.get("test_mode")):
            test_mode += 1
        if st in LIVE_SUB_STATUSES:
            live += 1
            if proc == "paypal":
                live_paypal += 1
            else:
                live_card += 1
            vid = r.get("variant_id") or r.get("variant_name")
            if vid not in (None, ""):
                variants.add(str(vid))
    return {
        "total": len(records),
        "active_or_live": live,
        "live_definition": sorted(LIVE_SUB_STATUSES),
        "by_status": dict(sorted(by_status.items())),
        "live_paid_by_card_or_other": live_card,
        "live_paid_by_paypal": live_paypal,
        "payment_processors": dict(sorted(processors.items())),
        "distinct_live_variants": len(variants),
        "test_mode_records": test_mode,
        "unknown_status_records": unknown_status,
    }


def analyse_license_keys(records: list[dict[str, Any]], as_of: datetime) -> dict[str, Any]:
    by_status: dict[str, int] = {}
    preserve = 0
    expired = 0
    disabled = 0
    activated = 0
    activations_total = 0
    unlimited = 0
    over_limit = 0
    missing_key = 0
    seen: dict[str, int] = {}
    for r in records:
        st = _status(r)
        is_disabled = _to_bool(r.get("disabled")) or st == "disabled"
        exp = _parse_dt(r.get("expires_at"))
        is_expired = st == "expired" or (exp is not None and exp < as_of)
        if not st:
            st = "disabled" if is_disabled else ("expired" if is_expired else "unknown")
        by_status[st] = by_status.get(st, 0) + 1
        key = str(r.get("key") or "").strip()
        if not key:
            missing_key += 1
        else:
            seen[key] = seen.get(key, 0) + 1
        limit = _to_int(r.get("activation_limit"))
        count = _to_int(r.get("instances_count"))
        if count is None:
            count = _to_int(r.get("activation_usage")) or 0
        if is_disabled:
            disabled += 1
            continue
        if is_expired:
            expired += 1
            continue
        preserve += 1
        activations_total += count
        if count > 0:
            activated += 1
        if limit in (None, 0):
            unlimited += 1
        elif count > limit:
            over_limit += 1
    duplicates = sum(n - 1 for n in seen.values() if n > 1)
    return {
        "total": len(records),
        "at_risk_if_not_preserved": preserve,
        "at_risk_definition": "not disabled and not expired as of the report date (includes inactive keys that were issued but never activated)",
        "keys_with_activations": activated,
        "activations_to_carry_over": activations_total,
        "expired": expired,
        "disabled": disabled,
        "unlimited_activation_keys": unlimited,
        "activations_above_limit": over_limit,
        "duplicate_key_strings": duplicates,
        "records_missing_key_string": missing_key,
        "by_status": dict(sorted(by_status.items())),
    }


def analyse_products(records: list[dict[str, Any]]) -> dict[str, Any]:
    products: set[str] = set()
    subscription_variants = 0
    licensed = 0
    for r in records:
        pid = r.get("product_id") or r.get("id") or r.get("name")
        if pid not in (None, ""):
            products.add(str(pid))
        if _to_bool(r.get("is_subscription")) or str(r.get("interval") or "").strip():
            subscription_variants += 1
        if _to_bool(r.get("has_license_keys")) or _to_bool(r.get("license_keys")):
            licensed += 1
    return {
        "rows": len(records),
        "distinct_products": len(products),
        "subscription_rows": subscription_variants,
        "rows_flagged_with_license_keys": licensed,
    }


def webhook_inventory(events: list[str] | None, subs: dict, keys: dict) -> dict[str, Any]:
    inferred = events is None
    if inferred:
        events = list(DEFAULT_EVENTS_BASE)
        if subs["total"]:
            events += DEFAULT_EVENTS_SUBS
        if keys["total"]:
            events += DEFAULT_EVENTS_KEYS
    rows = []
    unknown = []
    seen: set[str] = set()
    for ev in events or []:
        ev_n = ev.strip().lower()
        if not ev_n or ev_n in seen:
            continue
        seen.add(ev_n)
        if ev_n in WEBHOOK_MAP:
            norm, paddle, dodo = WEBHOOK_MAP[ev_n]
            rows.append({"lemon_squeezy": ev_n, "normalized": norm, "paddle": paddle, "dodo": dodo})
        else:
            unknown.append(ev_n)
            rows.append({"lemon_squeezy": ev_n, "normalized": "unmapped", "paddle": "review manually", "dodo": "review manually"})
    return {
        "inferred_from_exports": inferred,
        "count": len(rows),
        "events": rows,
        "unknown_events": unknown,
    }


def estimate_hours(subs: dict, keys: dict, products: dict, hooks: dict) -> dict[str, Any]:
    items: list[tuple[str, float]] = [("Base: catalog, checkout links, environment and webhook endpoint setup", 4.0)]
    if products["rows"]:
        items.append(("Recreate " + str(products["rows"]) + " product/variant rows", round(min(6.0, 0.25 * products["rows"]), 1)))
    if subs["active_or_live"]:
        items.append(("Subscription migration planning, customer communication and reconciliation", 3.0))
        items.append(("Check " + str(subs["active_or_live"]) + " live subscriptions after import", round(min(12.0, subs["active_or_live"] * 0.02), 1)))
    if subs["live_paid_by_paypal"]:
        items.append((str(subs["live_paid_by_paypal"]) + " live PayPal subscriptions need a customer-led move", round(min(8.0, 1.0 + subs["live_paid_by_paypal"] * 0.1), 1)))
    if hooks["count"]:
        items.append(("Remap and retest " + str(hooks["count"]) + " webhook events", round(hooks["count"] * 0.75, 1)))
    if keys["at_risk_if_not_preserved"]:
        items.append(("License key bridge: import keys and activations, dual-check validation endpoint", 6.0))
        items.append(("Verify " + str(keys["at_risk_if_not_preserved"]) + " preserved keys against sample activations", round(min(6.0, keys["at_risk_if_not_preserved"] * 0.005), 1)))
    items.append(("Cutover rehearsal in test mode and rollback plan", 2.0))
    total = round(sum(h for _, h in items), 1)
    return {
        "estimated_hours": total,
        "estimated_working_days": round(total / 6.0, 1),
        "breakdown": [{"item": name, "hours": h} for name, h in items],
        "note": "Planning heuristic for one engineer who knows the codebase. Not a quote.",
    }


def recommend(subs: dict, keys: dict, country: str | None, stripe_eligible: str, needs_mor: bool) -> dict[str, Any]:
    scores = {"paddle": 0.0, "dodo": 0.0, "creem": 0.0}
    reasons: dict[str, list[str]] = {"paddle": [], "dodo": [], "creem": []}
    caveats: list[str] = []
    key_risk = keys["at_risk_if_not_preserved"]
    live = subs["active_or_live"]

    if key_risk:
        scores["dodo"] += 2
        scores["creem"] += 2
        reasons["dodo"].append("Dodo Migrate documents importing Lemon Squeezy license keys with customer and product mappings.")
        reasons["creem"].append("Creem documents built-in license keys and file delivery, and its migration copies license key settings.")
        scores["paddle"] -= 1
        reasons["paddle"].append("Paddle does not include license keys; you rebuild licensing yourself (this kit's license_key_bridge covers that).")
    if live:
        scores["paddle"] += 2
        reasons["paddle"].append("Paddle documents an assisted migration that moves eligible card subscriptions without customers re-entering card details.")
        reasons["dodo"].append("Dodo Migrate states it does not migrate subscriptions, payment history or saved cards.")
    if subs["live_paid_by_paypal"]:
        caveats.append(
            str(subs["live_paid_by_paypal"]) + " live subscriptions are paid through PayPal. PayPal payment details cannot be transferred to card-based providers; those customers must check out again."
        )
    if needs_mor:
        caveats.append("All three candidates act as merchant of record, like Lemon Squeezy. Confirm each one's supported seller countries for your business before committing.")
    else:
        caveats.append("You indicated you do not need a merchant of record; a direct processor can work if it supports your country, but tax registration and filing become your responsibility.")
    if stripe_eligible == "yes":
        caveats.append("You marked the business eligible for Stripe Managed Payments. Managed Payments does not include license keys or file delivery, so existing keys still need a bridge or a licensing app.")
    elif stripe_eligible == "no":
        caveats.append("You marked the business not eligible for Stripe Managed Payments, so a different provider is required before 2027-03-31.")
    if country:
        caveats.append("Seller country supplied: " + country.upper() + ". Check it against each provider's current supported-country list; this tool does not hard-code those lists because they change.")

    order = sorted(scores, key=lambda k: (-scores[k], ["paddle", "dodo", "creem"].index(k)))
    top = order[0]
    confidence = "medium" if scores[order[0]] - scores[order[1]] >= 2 else "low"
    names = {"paddle": "Paddle Billing", "dodo": "Dodo Payments", "creem": "Creem"}
    return {
        "recommended": top,
        "recommended_name": names[top],
        "confidence": confidence,
        "ranking": [{"provider": p, "name": names[p], "score": scores[p], "reasons": reasons[p]} for p in order],
        "caveats": caveats,
        "note": "Heuristic based on public provider migration docs as of 2026-12-26. Verify pricing, country support and license-key import behaviour with the provider before migrating.",
    }


def build_report(
    inputs: list[tuple[Path, str | None]],
    *,
    as_of: date,
    country: str | None,
    stripe_eligible: str,
    needs_mor: bool,
    events: list[str] | None,
) -> dict[str, Any]:
    buckets: dict[str, list[dict[str, Any]]] = {"subscriptions": [], "license_keys": [], "products": []}
    files = []
    warnings: list[str] = []
    for path, forced in inputs:
        records = load_file(path)
        kind = classify(records, path, forced)
        files.append({"file": path.name, "kind": kind, "records": len(records)})
        if kind == "unknown":
            warnings.append(path.name + ": could not tell whether this is subscriptions, license keys or products; skipped. Use --subscriptions/--license-keys/--products to set it.")
            continue
        if not records:
            warnings.append(path.name + ": no records found (" + kind + ").")
        buckets[kind].extend(records)

    as_of_dt = datetime(as_of.year, as_of.month, as_of.day, 23, 59, 59, tzinfo=timezone.utc)
    subs = analyse_subscriptions(buckets["subscriptions"])
    keys = analyse_license_keys(buckets["license_keys"], as_of_dt)
    products = analyse_products(buckets["products"])
    hooks = webhook_inventory(events, subs, keys)
    hours = estimate_hours(subs, keys, products, hooks)
    rec = recommend(subs, keys, country, stripe_eligible, needs_mor)

    if subs["test_mode_records"]:
        warnings.append(str(subs["test_mode_records"]) + " subscription records are test-mode data.")
    if keys["duplicate_key_strings"]:
        warnings.append(str(keys["duplicate_key_strings"]) + " duplicate license key strings found; deduplicate before import.")
    if keys["records_missing_key_string"]:
        warnings.append(str(keys["records_missing_key_string"]) + " license key records have no key string (only key_short?). Export the full key.")
    if keys["activations_above_limit"]:
        warnings.append(str(keys["activations_above_limit"]) + " keys have more activations than their activation_limit.")
    if subs["unknown_status_records"]:
        warnings.append(str(subs["unknown_status_records"]) + " subscriptions have an unrecognised status.")
    if hooks["unknown_events"]:
        warnings.append("Unrecognised webhook events: " + ", ".join(hooks["unknown_events"]))

    days_left = (SHUTDOWN_DATE - as_of).days
    checklist = [
        "Export customers, orders, subscriptions and license keys (including activation counts) from Lemon Squeezy and keep a copy.",
        "Decide the target provider and open a test-mode / sandbox account.",
        "Recreate products, variants/prices and discounts in the target provider.",
    ]
    if subs["active_or_live"]:
        checklist.append("Plan how each live subscription moves (provider-assisted import vs customer-led checkout) and tell subscribers before cutover.")
    if keys["at_risk_if_not_preserved"]:
        checklist.append("Import existing license key strings and activation counts into your own license store (see sql/license_key_bridge.sql) so customers never re-enter keys.")
        checklist.append("If your app calls the Lemon Squeezy License API, ship a dual-check validator that accepts the preserved keys before 2027-03-31.")
    checklist.append("Remap webhook handlers using adapters/ and verify the new provider's signature scheme.")
    checklist.append("Run a cutover rehearsal in test mode, then switch new checkouts and keep Lemon Squeezy read-only until the deadline.")

    return {
        "schema_version": "1.0",
        "tool": TOOL_NAME,
        "tool_version": __version__,
        "as_of": as_of.isoformat(),
        "shutdown_date": SHUTDOWN_DATE.isoformat(),
        "days_until_shutdown": days_left,
        "inputs": files,
        "subscriptions": subs,
        "license_keys": keys,
        "products": products,
        "webhooks": hooks,
        "estimate": hours,
        "recommendation": rec,
        "checklist": checklist,
        "warnings": warnings,
        "sources": list(SOURCES),
        "help": {
            "done_for_you_migration": SERVICE_URL,
            "contact": SUPPORT_EMAIL,
            "packages_usd": {"migration_pr": 299, "subscriptions_signing_secret_cutover": 599, "dual_track_license_key_verification": 799},
        },
    }


def render_markdown(rep: dict[str, Any]) -> str:
    s, k, p, w, e, r = (rep[x] for x in ("subscriptions", "license_keys", "products", "webhooks", "estimate", "recommendation"))
    L: list[str] = []
    L.append("# Lemon Squeezy migration readiness report")
    L.append("")
    L.append("- Report date: " + rep["as_of"])
    L.append("- Lemon Squeezy stops processing payments: **" + rep["shutdown_date"] + "** (" + str(rep["days_until_shutdown"]) + " days left)")
    L.append("- Generated by " + rep["tool"] + " " + rep["tool_version"])
    L.append("")
    L.append("## Inputs")
    L.append("")
    L.append("| File | Detected as | Records |")
    L.append("| --- | --- | ---: |")
    for f in rep["inputs"]:
        L.append("| " + f["file"] + " | " + f["kind"] + " | " + str(f["records"]) + " |")
    L.append("")
    L.append("## Summary")
    L.append("")
    L.append("| Metric | Value |")
    L.append("| --- | ---: |")
    L.append("| Subscriptions in export | " + str(s["total"]) + " |")
    L.append("| Live subscriptions to move | " + str(s["active_or_live"]) + " |")
    L.append("| Live subscriptions paid via PayPal | " + str(s["live_paid_by_paypal"]) + " |")
    L.append("| License keys in export | " + str(k["total"]) + " |")
    L.append("| License keys at risk if not preserved | " + str(k["at_risk_if_not_preserved"]) + " |")
    L.append("| Activations to carry over | " + str(k["activations_to_carry_over"]) + " |")
    L.append("| Product/variant rows | " + str(p["rows"]) + " |")
    L.append("| Webhook events needing remapping | " + str(w["count"]) + " |")
    L.append("| Estimated migration effort (hours) | " + str(e["estimated_hours"]) + " |")
    L.append("| Suggested provider | " + r["recommended_name"] + " |")
    L.append("")
    L.append("## Subscriptions")
    L.append("")
    if s["by_status"]:
        L.append("| Status | Count |")
        L.append("| --- | ---: |")
        for st, n in s["by_status"].items():
            L.append("| " + st + " | " + str(n) + " |")
    else:
        L.append("No subscription records supplied.")
    L.append("")
    L.append("Live = status in " + ", ".join(s["live_definition"]) + ". A cancelled subscription keeps access until its ends_at date.")
    L.append("")
    L.append("## License keys")
    L.append("")
    L.append("Stripe Managed Payments does not include license keys or file delivery (Lemon Squeezy comparison page), and Paddle lists license keys as yours to rebuild. Keys your customers already use must be exported and validated by your own app or a licensing provider.")
    L.append("")
    L.append("| Metric | Value |")
    L.append("| --- | ---: |")
    for label, field in (
        ("Total", "total"),
        ("At risk if not preserved", "at_risk_if_not_preserved"),
        ("Keys with activations", "keys_with_activations"),
        ("Activations to carry over", "activations_to_carry_over"),
        ("Expired", "expired"),
        ("Disabled", "disabled"),
        ("Unlimited activations", "unlimited_activation_keys"),
        ("Duplicate key strings", "duplicate_key_strings"),
    ):
        L.append("| " + label + " | " + str(k[field]) + " |")
    L.append("")
    L.append("## Webhook events to remap")
    L.append("")
    if w["inferred_from_exports"]:
        L.append("No event list supplied, so this is the typical set inferred from the exports. Pass `--events` with the events your app actually handles.")
        L.append("")
    L.append("| Lemon Squeezy | Normalized | Paddle Billing | Dodo Payments |")
    L.append("| --- | --- | --- | --- |")
    for row in w["events"]:
        L.append("| " + row["lemon_squeezy"] + " | " + row["normalized"] + " | " + row["paddle"] + " | " + row["dodo"] + " |")
    L.append("")
    L.append("## Effort estimate")
    L.append("")
    L.append("| Item | Hours |")
    L.append("| --- | ---: |")
    for row in e["breakdown"]:
        L.append("| " + row["item"] + " | " + str(row["hours"]) + " |")
    L.append("| **Total** | **" + str(e["estimated_hours"]) + "** (~" + str(e["estimated_working_days"]) + " working days) |")
    L.append("")
    L.append(e["note"])
    L.append("")
    L.append("## Provider suggestion")
    L.append("")
    L.append("Suggested: **" + r["recommended_name"] + "** (confidence: " + r["confidence"] + ")")
    L.append("")
    for row in r["ranking"]:
        L.append("- " + row["name"] + " (score " + ("%g" % row["score"]) + ")")
        for reason in row["reasons"]:
            L.append("  - " + reason)
    if r["caveats"]:
        L.append("")
        L.append("Caveats:")
        for c in r["caveats"]:
            L.append("- " + c)
    L.append("")
    L.append(r["note"])
    L.append("")
    L.append("## Checklist")
    L.append("")
    for c in rep["checklist"]:
        L.append("- [ ] " + c)
    L.append("")
    if rep["warnings"]:
        L.append("## Warnings")
        L.append("")
        for c in rep["warnings"]:
            L.append("- " + c)
        L.append("")
    L.append("## Sources")
    L.append("")
    for src in rep["sources"]:
        L.append("- [" + src["label"] + "](" + src["url"] + ")")
    L.append("")
    L.append("---")
    L.append("")
    L.append("Need this done for you? Tested migration PR within 48h, to Paddle, Dodo or Creem: " + SERVICE_URL + " ($299 Migration PR / $599 Subscriptions + Signing Secret Cutover / $799 Dual-Track Legacy License Key Verification API) or " + SUPPORT_EMAIL + ".")
    L.append("")
    return "\n".join(L)


def _expand(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        path = Path(p)
        if path.is_dir():
            out.extend(sorted(c for c in path.iterdir() if c.suffix.lower() in {".json", ".csv"} and c.is_file()))
        else:
            out.append(path)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog=TOOL_NAME,
        description="Audit Lemon Squeezy exports and produce a migration readiness report (Markdown by default, JSON with --json).",
    )
    ap.add_argument("paths", nargs="*", help="Export files (.json/.csv) or a directory of them")
    ap.add_argument("--subscriptions", action="append", default=[], metavar="FILE", help="Subscriptions export (repeatable)")
    ap.add_argument("--license-keys", action="append", default=[], metavar="FILE", help="License keys export (repeatable)")
    ap.add_argument("--products", action="append", default=[], metavar="FILE", help="Products/variants export (repeatable)")
    ap.add_argument("--events", help="Comma-separated Lemon Squeezy webhook events your app handles")
    ap.add_argument("--events-file", help="File with one webhook event name per line")
    ap.add_argument("--country", help="Seller business country (ISO code), recorded in the report")
    ap.add_argument("--stripe-eligible", choices=["yes", "no", "unknown"], default="unknown", help="Whether the business can use Stripe Managed Payments")
    ap.add_argument("--no-mor", action="store_true", help="You do not need a merchant of record")
    ap.add_argument("--as-of", help="Report date YYYY-MM-DD (default: today, UTC)")
    ap.add_argument("--json", action="store_true", help="Print the JSON report to stdout (for agents and CI)")
    ap.add_argument("--out-dir", help="Write migration-report.md and migration-report.json into this directory")
    ap.add_argument("--fail-on-risk", action="store_true", help="Exit with code 3 if live subscriptions or at-risk license keys exist (for CI)")
    ap.add_argument("--version", action="version", version=TOOL_NAME + " " + __version__)
    args = ap.parse_args(argv)

    inputs: list[tuple[Path, str | None]] = [(p, None) for p in _expand(args.paths)]
    inputs += [(Path(p), "subscriptions") for p in args.subscriptions]
    inputs += [(Path(p), "license_keys") for p in args.license_keys]
    inputs += [(Path(p), "products") for p in args.products]
    if not inputs:
        ap.error("provide at least one export file or directory")
    missing = [str(p) for p, _ in inputs if not p.exists()]
    if missing:
        print("error: file not found: " + ", ".join(missing), file=sys.stderr)
        return 2

    if args.as_of:
        try:
            as_of = date.fromisoformat(args.as_of)
        except ValueError:
            print("error: --as-of must be YYYY-MM-DD", file=sys.stderr)
            return 2
    else:
        as_of = datetime.now(timezone.utc).date()

    events: list[str] | None = None
    if args.events:
        events = [e for e in args.events.split(",") if e.strip()]
    if args.events_file:
        try:
            lines = Path(args.events_file).read_text(encoding="utf-8").splitlines()
        except OSError:
            print("error: cannot read events file " + args.events_file, file=sys.stderr)
            return 2
        events = (events or []) + [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]

    try:
        rep = build_report(
            inputs,
            as_of=as_of,
            country=args.country,
            stripe_eligible=args.stripe_eligible,
            needs_mor=not args.no_mor,
            events=events,
        )
    except InputError as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 2

    md = render_markdown(rep)
    js = json.dumps(rep, indent=2, ensure_ascii=False) + "\n"
    if args.out_dir:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "migration-report.md").write_text(md, encoding="utf-8")
        (out / "migration-report.json").write_text(js, encoding="utf-8")
    if args.json:
        sys.stdout.write(js)
    elif not args.out_dir:
        sys.stdout.write(md)
    else:
        sys.stdout.write("Wrote " + str(Path(args.out_dir) / "migration-report.md") + " and migration-report.json\n")

    if args.fail_on_risk and (rep["subscriptions"]["active_or_live"] or rep["license_keys"]["at_risk_if_not_preserved"]):
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
