// Helper used by tests/test_webhook_adapters.py. Not part of the library.
import { readFileSync } from "node:fs";
import { createHmac } from "node:crypto";

const root = process.argv[2];
const { adaptLemonSqueezyForPaddle, paddleStatusToLemonSqueezy } = await import(root + "/adapters/ls-to-paddle-webhook.ts");
const { adaptLemonSqueezyForDodo } = await import(root + "/adapters/ls-to-dodo-webhook.ts");
const { normalizeLemonSqueezyEvent, verifyLemonSqueezySignature } = await import(root + "/adapters/normalize.ts");
const load = (n) => JSON.parse(readFileSync(root + "/examples/webhooks/" + n + ".json", "utf8"));

const out = {};
for (const n of ["order_created", "subscription_created", "subscription_updated", "subscription_cancelled", "license_key_created"]) {
  const p = adaptLemonSqueezyForPaddle(load(n));
  const d = adaptLemonSqueezyForDodo(load(n));
  out[n] = {
    type: p.normalized.type,
    paddle: p.mapping.paddle_events,
    dodo: d.mapping.dodo_events,
    norm: p.normalized,
    preserve: p.preserve_license_key,
  };
}
out.unknown_event = adaptLemonSqueezyForPaddle({ meta: { event_name: "affiliate_activated" }, data: { type: "affiliates", id: "1", attributes: {} } });
for (const [name, bad] of [["missing_event_name", { data: {} }], ["null_payload", null]]) {
  try {
    normalizeLemonSqueezyEvent(bad);
    out[name] = false;
  } catch (e) {
    out[name] = e instanceof Error && e.name !== "TypeError" ? true : e instanceof TypeError ? "typeerror" : true;
  }
}
const body = JSON.stringify(load("order_created"));
const sig = createHmac("sha256", "whsec_test").update(body).digest("hex");
out.sig_ok = await verifyLemonSqueezySignature(body, sig, "whsec_test");
out.sig_bad = await verifyLemonSqueezySignature(body, sig.replace(/^./, sig[0] === "a" ? "b" : "a"), "whsec_test");
out.sig_missing = await verifyLemonSqueezySignature(body, null, "whsec_test");
out.sig_wrong_secret = await verifyLemonSqueezySignature(body, sig, "other");
out.status = [
  paddleStatusToLemonSqueezy("trialing"),
  paddleStatusToLemonSqueezy("active", "cancel"),
  paddleStatusToLemonSqueezy("canceled"),
  paddleStatusToLemonSqueezy("paused"),
];
console.log(JSON.stringify(out));
