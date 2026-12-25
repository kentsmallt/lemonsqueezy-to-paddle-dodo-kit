/**
 * Shared normalizer: Lemon Squeezy webhook payloads -> provider-neutral billing events.
 *
 * Zero dependencies. Runs on Node.js 22.18+ / 23.6+ (native TypeScript type stripping)
 * and can be compiled with `tsc` for older runtimes.
 *
 * The normalized event is what your application code should consume, so swapping
 * Lemon Squeezy for Paddle, Dodo Payments or Creem only changes the adapter,
 * not your entitlement logic.
 */

export type NormalizedEventType =
  | "order.paid"
  | "order.refunded"
  | "subscription.created"
  | "subscription.updated"
  | "subscription.cancel_scheduled"
  | "subscription.resumed"
  | "subscription.ended"
  | "subscription.paused"
  | "subscription.unpaused"
  | "subscription.plan_changed"
  | "subscription.renewed"
  | "subscription.payment_failed"
  | "subscription.payment_refunded"
  | "license.issued"
  | "license.updated"
  | "unknown";

export interface LemonSqueezyWebhook {
  meta?: {
    event_name?: string;
    custom_data?: Record<string, unknown>;
    [key: string]: unknown;
  };
  data?: {
    type?: string;
    id?: string | number;
    attributes?: Record<string, any>;
  };
}

export interface NormalizedBillingEvent {
  schema: "billing.normalized.v1";
  source: "lemon_squeezy";
  source_event: string;
  type: NormalizedEventType;
  occurred_at: string | null;
  test_mode: boolean;
  customer: {
    id: string | null;
    email: string | null;
    name: string | null;
    /** Your own user id, passed as checkout custom data (meta.custom_data). */
    external_user_id: string | null;
  };
  resource: {
    kind: "order" | "subscription" | "subscription_invoice" | "license_key" | "unknown";
    id: string | null;
    order_id: string | null;
    subscription_id: string | null;
  };
  product: {
    product_id: string | null;
    variant_id: string | null;
    product_name: string | null;
    variant_name: string | null;
  };
  money: {
    currency: string | null;
    /** Minor units as sent by Lemon Squeezy (e.g. cents). */
    total: number | null;
    refunded: boolean | null;
  } | null;
  subscription: {
    status: string | null;
    cancelled: boolean | null;
    renews_at: string | null;
    ends_at: string | null;
    trial_ends_at: string | null;
    payment_processor: string | null;
    /** True while the customer should keep access. */
    grants_access: boolean | null;
  } | null;
  license_key: {
    id: string | null;
    /** The exact key string the customer already has. Preserve it verbatim. */
    key: string | null;
    status: string | null;
    activation_limit: number | null;
    instances_count: number | null;
    disabled: boolean;
    expires_at: string | null;
  } | null;
  custom_data: Record<string, unknown>;
}

export const LS_EVENT_TO_NORMALIZED: Record<string, NormalizedEventType> = {
  order_created: "order.paid",
  order_refunded: "order.refunded",
  subscription_created: "subscription.created",
  subscription_updated: "subscription.updated",
  subscription_cancelled: "subscription.cancel_scheduled",
  subscription_resumed: "subscription.resumed",
  subscription_expired: "subscription.ended",
  subscription_paused: "subscription.paused",
  subscription_unpaused: "subscription.unpaused",
  subscription_plan_changed: "subscription.plan_changed",
  subscription_payment_success: "subscription.renewed",
  subscription_payment_failed: "subscription.payment_failed",
  subscription_payment_refunded: "subscription.payment_refunded",
  license_key_created: "license.issued",
  license_key_updated: "license.updated",
};

const ACCESS_STATUSES = new Set(["active", "on_trial", "past_due", "cancelled"]);

function str(v: unknown): string | null {
  if (v === null || v === undefined || v === "") return null;
  return String(v);
}

function num(v: unknown): number | null {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

function bool(v: unknown): boolean {
  if (typeof v === "boolean") return v;
  if (typeof v === "number") return v !== 0;
  if (typeof v === "string") return ["1", "true", "yes"].includes(v.trim().toLowerCase());
  return false;
}

function resourceKind(dataType: string | undefined, eventName: string): NormalizedBillingEvent["resource"]["kind"] {
  switch (dataType) {
    case "orders":
      return "order";
    case "subscriptions":
      return "subscription";
    case "subscription-invoices":
      return "subscription_invoice";
    case "license-keys":
      return "license_key";
  }
  if (eventName.startsWith("license_key_")) return "license_key";
  if (eventName.startsWith("subscription_payment_")) return "subscription_invoice";
  if (eventName.startsWith("subscription_")) return "subscription";
  if (eventName.startsWith("order_")) return "order";
  return "unknown";
}

export class WebhookShapeError extends Error {}

/** Normalize one Lemon Squeezy webhook payload. */
export function normalizeLemonSqueezyEvent(payload: LemonSqueezyWebhook): NormalizedBillingEvent {
  if (!payload || typeof payload !== "object" || !payload.data || typeof payload.data !== "object") {
    throw new WebhookShapeError("payload must be a Lemon Squeezy webhook object with a data object");
  }
  const eventName = String(payload.meta?.event_name ?? "").trim();
  if (!eventName) {
    throw new WebhookShapeError("payload.meta.event_name is missing");
  }
  const a = payload.data.attributes ?? {};
  const kind = resourceKind(payload.data.type, eventName);
  const id = str(payload.data.id);
  const custom = (payload.meta?.custom_data ?? {}) as Record<string, unknown>;
  const item = (a.first_order_item ?? {}) as Record<string, unknown>;

  const isSubscription = kind === "subscription" || kind === "subscription_invoice";
  const status = str(a.status);

  return {
    schema: "billing.normalized.v1",
    source: "lemon_squeezy",
    source_event: eventName,
    type: LS_EVENT_TO_NORMALIZED[eventName] ?? "unknown",
    occurred_at: str(a.updated_at) ?? str(a.created_at),
    test_mode: bool(a.test_mode),
    customer: {
      id: str(a.customer_id),
      email: str(a.user_email),
      name: str(a.user_name),
      external_user_id: str(custom.user_id),
    },
    resource: {
      kind,
      id,
      order_id: kind === "order" ? id : str(a.order_id),
      subscription_id: kind === "subscription" ? id : str(a.subscription_id),
    },
    product: {
      product_id: str(a.product_id) ?? str(item.product_id),
      variant_id: str(a.variant_id) ?? str(item.variant_id),
      product_name: str(a.product_name) ?? str(item.product_name),
      variant_name: str(a.variant_name) ?? str(item.variant_name),
    },
    money:
      kind === "order" || kind === "subscription_invoice"
        ? { currency: str(a.currency), total: num(a.total), refunded: a.refunded === undefined || a.refunded === null ? null : bool(a.refunded) }
        : null,
    subscription: isSubscription
      ? {
          status,
          cancelled: a.cancelled === undefined || a.cancelled === null ? null : bool(a.cancelled),
          renews_at: str(a.renews_at),
          ends_at: str(a.ends_at),
          trial_ends_at: str(a.trial_ends_at),
          payment_processor: str(a.payment_processor),
          grants_access: kind === "subscription" && status ? ACCESS_STATUSES.has(status) : null,
        }
      : null,
    license_key:
      kind === "license_key"
        ? {
            id,
            key: str(a.key),
            status,
            activation_limit: num(a.activation_limit),
            instances_count: num(a.instances_count),
            disabled: bool(a.disabled) || status === "disabled",
            expires_at: str(a.expires_at),
          }
        : null,
    custom_data: custom,
  };
}

/**
 * Verify a Lemon Squeezy webhook signature.
 * Lemon Squeezy sends `X-Signature`: hex HMAC-SHA256 of the raw request body with your signing secret.
 * Uses Web Crypto, available in Node.js 20+ and edge runtimes.
 */
export async function verifyLemonSqueezySignature(
  rawBody: string | Uint8Array,
  signatureHeader: string | null | undefined,
  secret: string,
): Promise<boolean> {
  if (!signatureHeader || !secret) return false;
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const body = typeof rawBody === "string" ? enc.encode(rawBody) : rawBody;
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, body as BufferSource));
  const expected = Array.from(mac, (b) => b.toString(16).padStart(2, "0")).join("");
  const given = signatureHeader.trim().toLowerCase();
  if (given.length !== expected.length) return false;
  let diff = 0;
  for (let i = 0; i < expected.length; i++) diff |= expected.charCodeAt(i) ^ given.charCodeAt(i);
  return diff === 0;
}
