import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required for adapter tests")


@pytest.fixture(scope="module")
def results():
    res = subprocess.run(
        [NODE, str(ROOT / "tests" / "adapter_runner.mjs"), str(ROOT)],
        capture_output=True, text=True, cwd=ROOT,
    )
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_order_created_mapping(results):
    r = results["order_created"]
    assert r["type"] == "order.paid"
    assert r["paddle"] == ["transaction.completed"]
    assert r["dodo"] == ["payment.succeeded"]
    n = r["norm"]
    assert n["resource"]["kind"] == "order"
    assert n["money"] == {"currency": "USD", "total": 4900, "refunded": False}
    assert n["product"]["product_name"] == "PixelForge Desktop"
    assert n["customer"]["external_user_id"] == "u_123"
    assert n["subscription"] is None and n["license_key"] is None


def test_subscription_created_mapping(results):
    r = results["subscription_created"]
    assert r["type"] == "subscription.created"
    assert r["paddle"] == ["subscription.created", "subscription.activated"]
    assert r["dodo"] == ["subscription.active"]
    s = r["norm"]["subscription"]
    assert s["status"] == "active" and s["grants_access"] is True
    assert r["norm"]["resource"]["subscription_id"] == "1001"


def test_subscription_updated_past_due(results):
    r = results["subscription_updated"]
    assert r["type"] == "subscription.updated"
    assert r["norm"]["subscription"]["status"] == "past_due"


def test_subscription_cancelled_keeps_access_until_end(results):
    r = results["subscription_cancelled"]
    assert r["type"] == "subscription.cancel_scheduled"
    assert r["paddle"] == ["subscription.updated"]
    assert r["dodo"] == ["subscription.cancelled"]
    s = r["norm"]["subscription"]
    assert s["cancelled"] is True
    assert s["ends_at"] == "2027-01-09T15:05:00.000000Z"
    assert s["grants_access"] is True
    assert s["payment_processor"] == "paypal"


def test_license_key_created_preserves_key_string(results):
    r = results["license_key_created"]
    assert r["type"] == "license.issued"
    assert r["dodo"] == ["license_key.created"]
    lk = r["norm"]["license_key"]
    assert lk["key"] == "3f1c2a9e-6b7d-4c8e-9f10-2a3b4c5d6e7f"
    assert lk["activation_limit"] == 3 and lk["instances_count"] == 2
    assert lk["disabled"] is False
    assert r["preserve"] == lk["key"]


def test_unknown_event_maps_to_unknown(results):
    r = results["unknown_event"]
    assert r["normalized"]["type"] == "unknown"
    assert r["mapping"]["paddle_events"] == []


def test_bad_shapes_raise(results):
    assert results["missing_event_name"] is True
    assert results["null_payload"] is True


def test_signature_verification(results):
    assert results["sig_ok"] is True
    assert results["sig_bad"] is False
    assert results["sig_missing"] is False
    assert results["sig_wrong_secret"] is False


def test_paddle_status_translation(results):
    assert results["status"] == ["on_trial", "cancelled", "expired", "paused"]


def test_example_handler_runs():
    res = subprocess.run([NODE, str(ROOT / "adapters" / "example-handler.ts")], capture_output=True, text=True, cwd=ROOT)
    assert res.returncode == 0, res.stderr
    assert "license.issued" in res.stdout
