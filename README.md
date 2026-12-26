# lemonsqueezy-to-paddle-dodo-kit

![Tests](https://img.shields.io/badge/tests-35%20passed%20(pytest%20%2B%20Node%2022)-10b981) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

![CLI Migration Audit Preview](assets/cli-audit-preview.png)

Zero-dependency toolkit for moving a Lemon Squeezy store to **Paddle Billing, Dodo Payments or Creem** before Lemon Squeezy stops processing payments on **2027-03-31**, with a bridge that keeps the license keys your customers already have.

> **Don't have time to migrate yourself?** Kent (@0xnut6) delivers a tested migration pull request within 48h: [marginlumen.com/migrate/lemon-squeezy](https://marginlumen.com/migrate/lemon-squeezy/). Fixed price $299 / $599 / $799, sandbox only. Questions: [support@marginlumen.com](mailto:support@marginlumen.com). Prefer to do it yourself? Self-serve kit ($29): [https://nutty230.gumroad.com/l/lemon-squeezy-migration-pro-29](https://nutty230.gumroad.com/l/lemon-squeezy-migration-pro-29) · Free fee calculator: [https://marginlumen.com/tools/lemon-squeezy-vs-paddle-vs-dodo-fee-calculator/](https://marginlumen.com/tools/lemon-squeezy-vs-paddle-vs-dodo-fee-calculator/).

## The problem

- **2026-11-16**: Lemon Squeezy closed new store sign-ups.
- **2027-03-31**: Lemon Squeezy stops processing payments, including subscription renewals. The [wind-down FAQ](https://docs.lemonsqueezy.com/migration/faq) says the deadline will not be extended and recommends starting no later than mid-January 2027.
- On 2026-12-26 that leaves **95 days**.

**The license key gap.** Lemon Squeezy generates license keys and runs the License API that desktop apps, plugins and templates call to activate and validate them. Its own [comparison page](https://docs.lemonsqueezy.com/migration/comparison) lists *Digital fulfillment and license keys* as included in Lemon Squeezy and **not included in Stripe Managed Payments** ("Connect a fulfillment or licensing app, or build your own integration"). [Paddle's mapping guide](https://developer.paddle.com/migrate/other-platforms/lemon-squeezy/data-and-workflow-mapping) likewise says license keys, files and download links are "yours to rebuild", and that if your software validates against Lemon Squeezy's License API you need to ship a build that validates against your own app before the shutdown.

So even after billing moves, every key you already issued has to keep validating, with the same key string and the same activation count, or paying customers get locked out. This kit covers that gap:

1. **Audit** your exports and see how many live subscriptions and license keys are affected, which webhooks need remapping, and a rough effort estimate.
2. **Normalize** Lemon Squeezy webhooks so your app logic no longer depends on one provider's payload shape, and see the Paddle / Dodo event that replaces each one.
3. **Preserve** existing license key strings and activation counts in your own database, and validate against it (dual-check with the Lemon Squeezy License API until the shutdown).

## What's inside

| Path | What it does |
| --- | --- |
| `ls_migrate_audit.py` | Python 3.10+ CLI, standard library only. Reads JSON:API responses, plain JSON arrays, webhook envelopes and CSV exports. Markdown report by default, `--json` for agents and CI. |
| `adapters/normalize.ts` | Lemon Squeezy webhook -> normalized `billing.normalized.v1` event, plus `X-Signature` verification (HMAC-SHA256). |
| `adapters/ls-to-paddle-webhook.ts` | Adds the Paddle Billing event mapping and Paddle -> Lemon Squeezy status translation. |
| `adapters/ls-to-dodo-webhook.ts` | Adds the Dodo Payments event mapping. |
| `adapters/example-handler.ts` | Runnable demo: one app handler consuming normalized events. |
| `sql/license_key_bridge.sql` | PostgreSQL / SQLite schema for preserved keys, activation instances and product id mapping. |
| `sql/import_license_keys.py` | Idempotent importer for license key exports (and optional activation instances) into SQLite, or PostgreSQL if `psycopg`/`psycopg2` is installed. |
| `examples/` | Fictional sample exports and webhook payloads so you can try everything immediately. |
| `llms.txt` | Machine-readable summary for AI agents. |

## Quickstart

```bash
git clone https://github.com/kentsmallt/lemonsqueezy-to-paddle-dodo-kit.git
cd lemonsqueezy-to-paddle-dodo-kit

# 1. Audit the bundled sample exports (Markdown)
python3 ls_migrate_audit.py examples

# 2. Same audit as JSON, for scripts, CI or AI agents
python3 ls_migrate_audit.py examples --json

# 3. Your own exports, with the webhook events your app handles
python3 ls_migrate_audit.py \
  --subscriptions subscriptions.json \
  --license-keys license_keys.csv \
  --products products.json \
  --events order_created,subscription_created,subscription_cancelled,license_key_created \
  --country TW --stripe-eligible no \
  --out-dir out

# 4. Preserve existing license keys in SQLite
python3 sql/import_license_keys.py --db bridge.sqlite --license-keys examples/license_keys.csv

# 5. Webhook adapter demo (Node.js 22.18+ / 23.6+, no npm install)
node adapters/example-handler.ts

# 6. Tests
python3 -m pytest -q
```

Export subscriptions, orders and license keys from your Lemon Squeezy dashboard, or pull them from the API (`GET /v1/subscriptions`, `GET /v1/license-keys`, `GET /v1/license-key-instances`). Keep the full `key` string in the license key export, not only `key_short`.

### CLI options

| Option | Meaning |
| --- | --- |
| `paths...` | Export files, or a directory of `.json` / `.csv` files. The type is detected from the JSON:API `type`, the columns, or the file name. |
| `--subscriptions`, `--license-keys`, `--products` | Set the file type explicitly (repeatable). |
| `--events`, `--events-file` | The Lemon Squeezy webhook events your app handles. Without them the CLI infers a typical set from the exports. |
| `--country`, `--stripe-eligible yes\|no\|unknown`, `--no-mor` | Context recorded in the provider suggestion. |
| `--as-of YYYY-MM-DD` | Report date used for the countdown and expiry checks (default: today, UTC). |
| `--json` | Print JSON to stdout. |
| `--out-dir DIR` | Write `migration-report.md` and `migration-report.json`. |
| `--fail-on-risk` | Exit code 3 if live subscriptions or at-risk license keys exist. |

Exit codes: `0` ok, `2` input error, `3` risk found with `--fail-on-risk`.

## Sample output

`python3 ls_migrate_audit.py examples --as-of 2026-12-26` (excerpt):

```markdown
# Lemon Squeezy migration readiness report

- Report date: 2026-12-26
- Lemon Squeezy stops processing payments: **2027-03-31** (95 days left)

## Summary

| Metric | Value |
| --- | ---: |
| Subscriptions in export | 9 |
| Live subscriptions to move | 7 |
| Live subscriptions paid via PayPal | 2 |
| License keys in export | 9 |
| License keys at risk if not preserved | 7 |
| Activations to carry over | 16 |
| Product/variant rows | 5 |
| Webhook events needing remapping | 10 |
| Estimated migration effort (hours) | 25.0 |
| Suggested provider | Dodo Payments |
```

Definitions used by the report:

- **Live subscriptions**: status `active`, `on_trial`, `paused`, `past_due`, `unpaid` or `cancelled`. A cancelled Lemon Squeezy subscription keeps access until `ends_at`.
- **License keys at risk if not preserved**: keys that are not disabled and not expired on the report date, including `inactive` keys that were issued but never activated.
- **Effort estimate**: a planning heuristic for one engineer who knows the codebase. It is not a quote.
- **Provider suggestion**: a transparent heuristic from public migration docs. Paddle documents an assisted migration for eligible card subscriptions; Dodo Migrate documents importing Lemon Squeezy license keys but not subscriptions; Creem documents built-in license keys. The suggestion does not check country support, pricing or account approval, so confirm those with the provider.

Adapter demo output:

```text
order_created            -> order.paid                     paddle: transaction.completed | dodo: payment.succeeded | app: grant purchase to ivy.nakamura@example.com
subscription_created     -> subscription.created           paddle: subscription.created, subscription.activated | dodo: subscription.active | app: activate subscription 1001
subscription_updated     -> subscription.updated           paddle: subscription.updated | dodo: subscription.updated | app: record event subscription_updated
subscription_cancelled   -> subscription.cancel_scheduled  paddle: subscription.updated | dodo: subscription.cancelled | app: keep access until 2027-01-09T15:05:00.000000Z
license_key_created      -> license.issued                 paddle: transaction.completed | dodo: license_key.created | app: store license key 3f1c2a9e-6b7d-4c8e-9f10-2a3b4c5d6e7f unchanged
```

## Webhook mapping

Paddle column from [Paddle's data and workflow mapping](https://developer.paddle.com/migrate/other-platforms/lemon-squeezy/data-and-workflow-mapping). Dodo column from the [Dodo Payments webhook events guide](https://docs.dodopayments.com/developer-resources/webhooks/intents/webhook-events-guide).

| Lemon Squeezy event | Normalized event | Paddle Billing | Dodo Payments |
| --- | --- | --- | --- |
| `order_created` | `order.paid` | `transaction.completed` | `payment.succeeded` |
| `order_refunded` | `order.refunded` | `adjustment.created` (action = refund) | `refund.succeeded` |
| `subscription_created` | `subscription.created` | `subscription.created`, then `subscription.activated` or `subscription.trialing` | `subscription.active` |
| `subscription_updated` | `subscription.updated` | `subscription.updated` | `subscription.updated` |
| `subscription_cancelled` | `subscription.cancel_scheduled` | `subscription.updated` (scheduled_change.action = cancel), later `subscription.canceled` | `subscription.cancelled` |
| `subscription_resumed` | `subscription.resumed` | `subscription.updated` (scheduled_change = null) | `subscription.reactivated` |
| `subscription_expired` | `subscription.ended` | `subscription.canceled` | `subscription.expired` |
| `subscription_paused` | `subscription.paused` | `subscription.paused` | `subscription.paused` |
| `subscription_unpaused` | `subscription.unpaused` | `subscription.resumed` | `subscription.unpaused` |
| `subscription_plan_changed` | `subscription.plan_changed` | `subscription.updated` | `subscription.plan_changed` |
| `subscription_payment_success` | `subscription.renewed` | `transaction.completed` (origin = subscription_recurring) | `subscription.renewed` |
| `subscription_payment_failed` | `subscription.payment_failed` | `transaction.payment_failed`, then `subscription.past_due` | `subscription.on_hold` |
| `subscription_payment_refunded` | `subscription.payment_refunded` | `adjustment.created` (action = refund) | `refund.succeeded` |
| `license_key_created` | `license.issued` | `transaction.completed`, then issue the key in your own app | `license_key.created` |
| `license_key_updated` | `license.updated` | none (your licensing store) | none documented (your licensing store) |

Signature headers also change: Lemon Squeezy sends `X-Signature` (hex HMAC-SHA256 of the raw body), Paddle sends `Paddle-Signature`, and Dodo follows the Standard Webhooks spec. Verify the new provider's signature with its SDK, and make handlers idempotent because providers can deliver an event more than once.

## License key bridge

```bash
python3 sql/import_license_keys.py --db bridge.sqlite --license-keys license_keys.json --instances license_key_instances.json
```

- Stores the original key string as the primary key, with status, `disabled`, `activation_limit` (NULL or 0 = unlimited, as in Lemon Squeezy), `instances_count`, expiry and the Lemon Squeezy ids.
- `license_key_bridge_valid` lists keys that are not disabled and not expired.
- Re-running the import updates existing rows instead of duplicating them.
- Dual-check pattern: look the key up in `license_key_bridge_valid` first; if it is missing and Lemon Squeezy is still running, fall back to the Lemon Squeezy License API and store the result. After 2027-03-31 only your bridge remains.

The schema was tested on SQLite. It uses only portable SQL (no `SERIAL`, no `AUTOINCREMENT`, `DROP VIEW IF EXISTS` before the view) so it also runs on PostgreSQL, but it has not been executed against a PostgreSQL server here.

## Tests

```bash
python3 -m pytest -q
```

The suite covers Markdown and JSON CLI output, fixture detection, CSV variants, empty exports, expired and disabled keys, error exit codes, the license key importer, and the TypeScript adapters (run through Node). The adapter tests are skipped if `node` is not installed.

## Limitations

- The kit does not call any provider API and does not move subscriptions or card data. Use each provider's own migration tooling for that.
- Provider mappings reflect public documentation read on 2026-12-26 and can change.
- Sample data in `examples/` is fictional.

## Done-for-you migration

If you would rather hand this off, Kent (@0xnut6) offers a fixed-price migration with a pull request delivered within 48h. You pay only after scope confirmation:

| Package | Price | Scope |
| --- | ---: | --- |
| Migration PR | $299 | Checkout + webhook migration for one project to Paddle, Dodo or Creem, delivered as a tested pull request. Subscription migration and license keys are not included. |
| Subscriptions + Signing Secret Cutover | $599 | Everything in the $299 package, plus subscription status mapping, webhook signing-secret cutover with retry and duplicate-event handling, and a cutover runbook. |
| Dual-Track Legacy License Key Verification API | $799 | Everything in the $599 package, plus a verification endpoint that checks the new provider first and then your exported Lemon Squeezy license records, and an import script that keeps existing key strings. |

- Details: [https://marginlumen.com/migrate/lemon-squeezy/](https://marginlumen.com/migrate/lemon-squeezy/)
- Email: [support@marginlumen.com](mailto:support@marginlumen.com)

Work is done in test mode / sandbox on a branch or PR. You switch production environment variables yourself. Passing a provider's merchant review (KYC) stays with you.

## License

[MIT](LICENSE) (c) 2026 Kent (@0xnut6)
