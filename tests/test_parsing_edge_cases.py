import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import ls_migrate_audit as audit

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "ls_migrate_audit.py"
AS_OF = datetime(2026, 12, 26, 23, 59, 59, tzinfo=timezone.utc)


def run_cli(*args):
    return subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, cwd=ROOT)


def test_empty_exports(tmp_path):
    subs = tmp_path / "subscriptions.json"
    subs.write_text('{"data": []}')
    keys = tmp_path / "license_keys.csv"
    keys.write_text("id,key,status,activation_limit,instances_count\n")
    blank = tmp_path / "products.json"
    blank.write_text("")
    res = run_cli(str(subs), str(keys), str(blank), "--as-of", "2026-12-26", "--json")
    assert res.returncode == 0, res.stderr
    rep = json.loads(res.stdout)
    assert rep["subscriptions"]["total"] == 0
    assert rep["license_keys"]["total"] == 0
    assert rep["products"]["rows"] == 0
    assert rep["webhooks"]["count"] == 2  # only order_created / order_refunded inferred
    assert sum("no records found" in w for w in rep["warnings"]) == 3
    md = run_cli(str(subs), "--as-of", "2026-12-26")
    assert "No subscription records supplied." in md.stdout


def test_expired_and_disabled_keys_are_not_at_risk():
    records = [
        {"key": "a", "status": "active", "instances_count": 1, "activation_limit": 2},
        {"key": "b", "status": "inactive", "instances_count": 0, "activation_limit": 2},
        {"key": "c", "status": "expired", "instances_count": 1},
        {"key": "d", "status": "active", "expires_at": "2026-01-01T00:00:00.000000Z"},
        {"key": "e", "status": "active", "disabled": 1},
        {"key": "f", "status": "disabled"},
        {"key": "g", "status": "active", "disabled": "true"},
        {"key": "h", "status": "active", "expires_at": "2027-06-01T00:00:00.000000Z"},
    ]
    k = audit.analyse_license_keys(records, AS_OF)
    assert k["total"] == 8
    assert k["at_risk_if_not_preserved"] == 3  # a, b, h
    assert k["expired"] == 2  # c, d (d expired by date)
    assert k["disabled"] == 3  # e, f, g
    assert k["activations_to_carry_over"] == 1


def test_csv_subscriptions_with_human_headers(tmp_path):
    p = tmp_path / "Subscriptions Export.csv"
    p.write_text(
        "ID,Status,Payment Processor,Renews At,User Email\n"
        "1,Active,stripe,2027-01-01,a@example.com\n"
        "2,Past due,paypal,2026-12-20,b@example.com\n"
        "3,Expired,stripe,2026-01-01,c@example.com\n"
    )
    res = run_cli(str(p), "--as-of", "2026-12-26", "--json")
    rep = json.loads(res.stdout)
    assert rep["inputs"][0]["kind"] == "subscriptions"
    assert rep["subscriptions"]["active_or_live"] == 2
    assert rep["subscriptions"]["live_paid_by_paypal"] == 1


def test_semicolon_csv(tmp_path):
    p = tmp_path / "license-keys.csv"
    p.write_text("id;key;status;activation_limit;instances_count\n1;abc;active;1;1\n2;def;disabled;1;0\n")
    res = run_cli(str(p), "--as-of", "2026-12-26", "--json")
    rep = json.loads(res.stdout)
    assert rep["license_keys"]["total"] == 2
    assert rep["license_keys"]["at_risk_if_not_preserved"] == 1


def test_plain_array_and_single_webhook_envelope(tmp_path):
    arr = tmp_path / "subs.json"
    arr.write_text(json.dumps([{"id": 1, "status": "active", "renews_at": "2027-01-01"}]))
    env = tmp_path / "hook.json"
    env.write_text((ROOT / "examples" / "webhooks" / "license_key_created.json").read_text())
    res = run_cli(str(arr), str(env), "--as-of", "2026-12-26", "--json")
    rep = json.loads(res.stdout)
    kinds = {f["file"]: f["kind"] for f in rep["inputs"]}
    assert kinds == {"subs.json": "subscriptions", "hook.json": "license_keys"}
    assert rep["license_keys"]["at_risk_if_not_preserved"] == 1


def test_unknown_file_is_skipped_with_warning(tmp_path):
    p = tmp_path / "random.json"
    p.write_text(json.dumps([{"foo": 1, "bar": 2}]))
    res = run_cli(str(p), "--json")
    assert res.returncode == 0
    rep = json.loads(res.stdout)
    assert rep["inputs"][0]["kind"] == "unknown"
    assert any("could not tell" in w for w in rep["warnings"])


def test_utf8_bom_csv(tmp_path):
    p = tmp_path / "license_keys.csv"
    p.write_bytes("\ufeffid,key,status,instances_count\n1,abc,active,2\n".encode("utf-8"))
    res = run_cli(str(p), "--as-of", "2026-12-26", "--json")
    rep = json.loads(res.stdout)
    assert rep["license_keys"]["total"] == 1
    assert rep["license_keys"]["activations_to_carry_over"] == 2


def test_unknown_events_flagged():
    res = run_cli("examples", "--events", "order_created,made_up_event,order_created", "--json")
    rep = json.loads(res.stdout)
    assert rep["webhooks"]["count"] == 2  # duplicate removed
    assert rep["webhooks"]["unknown_events"] == ["made_up_event"]


def test_recommendation_prefers_paddle_without_license_keys():
    subs = {"active_or_live": 10, "live_paid_by_paypal": 0}
    keys = {"at_risk_if_not_preserved": 0}
    rec = audit.recommend(subs, keys, None, "unknown", True)
    assert rec["recommended"] == "paddle"
    assert rec["confidence"] == "medium"


def test_recommendation_prefers_license_capable_provider_with_keys_only():
    subs = {"active_or_live": 0, "live_paid_by_paypal": 0}
    keys = {"at_risk_if_not_preserved": 50}
    rec = audit.recommend(subs, keys, None, "unknown", True)
    assert rec["recommended"] in {"dodo", "creem"}
