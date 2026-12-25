/**
 * Lemon Squeezy -> Dodo Payments webhook adapter.
 *
 * Normalizes a Lemon Squeezy webhook and tells you which Dodo Payments event(s)
 * replace it. Dodo event names follow the Dodo Payments webhook event guide
 * (payment.succeeded, subscription.active, subscription.cancelled, license_key.created, ...).
 * Zero dependencies.
 */
import {
  normalizeLemonSqueezyEvent,
  verifyLemonSqueezySignature,
  type LemonSqueezyWebhook,
  type NormalizedBillingEvent,
} from "./normalize.ts";

export interface DodoMapping {
  dodo_events: string[];
  note: string;
}

export const LS_TO_DODO: Record<string, DodoMapping> = {
  order_created: { dodo_events: ["payment.succeeded"], note: "" },
  order_refunded: { dodo_events: ["refund.succeeded"], note: "" },
  subscription_created: { dodo_events: ["subscription.active"], note: "Fired when a subscription is activated and recurring charges are scheduled." },
  subscription_updated: { dodo_events: ["subscription.updated"], note: "" },
  subscription_cancelled: { dodo_events: ["subscription.cancelled"], note: "Check whether access should continue until the end of the paid period." },
  subscription_expired: { dodo_events: ["subscription.expired"], note: "" },
  subscription_paused: { dodo_events: ["subscription.paused"], note: "" },
  subscription_unpaused: { dodo_events: ["subscription.unpaused"], note: "" },
  subscription_plan_changed: { dodo_events: ["subscription.plan_changed"], note: "" },
  subscription_payment_success: { dodo_events: ["subscription.renewed"], note: "" },
  subscription_payment_failed: { dodo_events: ["subscription.on_hold"], note: "Dodo puts a subscription on hold after a failed renewal." },
  subscription_payment_refunded: { dodo_events: ["refund.succeeded"], note: "" },
  license_key_created: { dodo_events: ["license_key.created"], note: "Dodo issues its own keys for new sales; keep validating previously issued Lemon Squeezy key strings via the bridge." },
  license_key_updated: { dodo_events: [], note: "No documented Dodo equivalent; handle activation state in your licensing store." },
};

export interface DodoAdaptedEvent {
  normalized: NormalizedBillingEvent;
  target: "dodo";
  mapping: DodoMapping;
  preserve_license_key: string | null;
}

export function adaptLemonSqueezyForDodo(payload: LemonSqueezyWebhook): DodoAdaptedEvent {
  const normalized = normalizeLemonSqueezyEvent(payload);
  const mapping = LS_TO_DODO[normalized.source_event] ?? {
    dodo_events: [],
    note: "No documented Dodo mapping; review manually.",
  };
  return {
    normalized,
    target: "dodo",
    mapping,
    preserve_license_key: normalized.license_key?.key ?? null,
  };
}

export { verifyLemonSqueezySignature };
