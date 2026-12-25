/**
 * Minimal dual-provider webhook handler sketch (Node.js 22.18+ / 23.6+).
 *
 * Run the demo against the bundled fixtures:
 *   node adapters/example-handler.ts
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { adaptLemonSqueezyForPaddle } from "./ls-to-paddle-webhook.ts";
import { adaptLemonSqueezyForDodo } from "./ls-to-dodo-webhook.ts";
import type { NormalizedBillingEvent } from "./normalize.ts";

/** Your application logic, written once against the normalized event. */
export function handleBillingEvent(event: NormalizedBillingEvent): string {
  switch (event.type) {
    case "order.paid":
      return "grant purchase to " + (event.customer.email ?? "unknown customer");
    case "subscription.created":
    case "subscription.renewed":
      return "activate subscription " + (event.resource.subscription_id ?? "?");
    case "subscription.cancel_scheduled":
      return "keep access until " + (event.subscription?.ends_at ?? "period end");
    case "subscription.ended":
      return "revoke subscription access";
    case "license.issued":
      return "store license key " + (event.license_key?.key ?? "?") + " unchanged";
    default:
      return "record event " + event.source_event;
  }
}

const fixtures = [
  "order_created",
  "subscription_created",
  "subscription_updated",
  "subscription_cancelled",
  "license_key_created",
];

const isMain = Boolean(process.argv[1] && process.argv[1].endsWith("example-handler.ts"));

if (isMain) {
  for (const name of fixtures) {
    const payload = JSON.parse(readFileSync(join(dirname(process.argv[1] ?? "."), "..", "examples", "webhooks", name + ".json"), "utf8"));
    const paddle = adaptLemonSqueezyForPaddle(payload);
    const dodo = adaptLemonSqueezyForDodo(payload);
    console.log(
      [
        name.padEnd(24),
        "-> " + paddle.normalized.type.padEnd(30),
        "paddle: " + (paddle.mapping.paddle_events.join(", ") || "-"),
        "| dodo: " + (dodo.mapping.dodo_events.join(", ") || "-"),
        "| app: " + handleBillingEvent(paddle.normalized),
      ].join(" "),
    );
  }
}
