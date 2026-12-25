/**
 * Lemon Squeezy -> Paddle Billing webhook adapter.
 *
 * During a migration you typically run both providers for a while. This adapter lets
 * your existing Lemon Squeezy handler logic consume a normalized event, and tells you
 * which Paddle Billing event(s) will replace each Lemon Squeezy event after cutover.
 *
 * Mapping source: Paddle "Data and workflow mapping between Lemon Squeezy and Paddle Billing".
 * Zero dependencies.
 */
import {
  normalizeLemonSqueezyEvent,
  verifyLemonSqueezySignature,
  type LemonSqueezyWebhook,
  type NormalizedBillingEvent,
} from "./normalize.ts";

export interface PaddleMapping {
  /** Paddle Billing events that carry the same meaning. Empty if you must handle it yourself. */
  paddle_events: string[];
  note: string;
}

export const LS_TO_PADDLE: Record<string, PaddleMapping> = {
  order_created: { paddle_events: ["transaction.completed"], note: "Or transaction.paid to act as soon as payment is captured." },
  order_refunded: { paddle_events: ["adjustment.created"], note: "adjustment.action = refund; check adjustment.status (approved vs pending_approval)." },
  customer_updated: { paddle_events: ["customer.updated"], note: "" },
  subscription_created: { paddle_events: ["subscription.created", "subscription.activated"], note: "subscription.trialing instead of subscription.activated when the subscription starts on a trial." },
  subscription_updated: { paddle_events: ["subscription.updated"], note: "" },
  subscription_cancelled: { paddle_events: ["subscription.updated"], note: "scheduled_change.action = cancel; subscription stays active until period end, then subscription.canceled." },
  subscription_resumed: { paddle_events: ["subscription.updated"], note: "scheduled_change is set to null." },
  subscription_expired: { paddle_events: ["subscription.canceled"], note: "Or subscription.paused if payment recovery is set to pause." },
  subscription_paused: { paddle_events: ["subscription.paused"], note: "" },
  subscription_unpaused: { paddle_events: ["subscription.resumed"], note: "" },
  subscription_plan_changed: { paddle_events: ["subscription.updated"], note: "Inspect items to detect the plan change." },
  subscription_payment_success: { paddle_events: ["transaction.completed"], note: "Renewals have origin = subscription_recurring." },
  subscription_payment_failed: { paddle_events: ["transaction.payment_failed", "subscription.past_due"], note: "" },
  subscription_payment_recovered: { paddle_events: ["transaction.completed", "subscription.updated"], note: "subscription.updated carries status = active." },
  subscription_payment_refunded: { paddle_events: ["adjustment.created"], note: "adjustment.action = refund." },
  license_key_created: { paddle_events: ["transaction.completed"], note: "Paddle does not issue license keys: generate or look up the key in your own licensing store." },
  license_key_updated: { paddle_events: [], note: "No Paddle equivalent: activation/deactivation lives in your own licensing store." },
};

export interface PaddleAdaptedEvent {
  normalized: NormalizedBillingEvent;
  target: "paddle";
  mapping: PaddleMapping;
  /**
   * For license events: the key string to preserve in your own license store
   * (see sql/license_key_bridge.sql). Null for non-license events.
   */
  preserve_license_key: string | null;
}

export function adaptLemonSqueezyForPaddle(payload: LemonSqueezyWebhook): PaddleAdaptedEvent {
  const normalized = normalizeLemonSqueezyEvent(payload);
  const mapping = LS_TO_PADDLE[normalized.source_event] ?? {
    paddle_events: [],
    note: "No documented Paddle mapping; review manually.",
  };
  return {
    normalized,
    target: "paddle",
    mapping,
    preserve_license_key: normalized.license_key?.key ?? null,
  };
}

export { verifyLemonSqueezySignature };

/**
 * Translate a Paddle Billing subscription status into the Lemon Squeezy vocabulary
 * your existing access checks may still use.
 */
export function paddleStatusToLemonSqueezy(
  status: string,
  scheduledChangeAction?: string | null,
): string {
  if (status === "active" && scheduledChangeAction === "cancel") return "cancelled";
  switch (status) {
    case "trialing":
      return "on_trial";
    case "active":
      return "active";
    case "past_due":
      return "past_due";
    case "paused":
      return "paused";
    case "canceled":
      return "expired";
    default:
      return status;
  }
}
