import json
import subprocess
import sys
from pathlib import Path

import ls_migrate_audit as audit

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples"
CLI = ROOT / "ls_migrate_audit.py"


def run_cli(*args):
    return subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, cwd=ROOT)


def test_markdown_report_on_sample_fixtures():
    res = run_cli("examples", "--as-of", "2026-12-26")
    assert res.returncode == 0, res.stderr
    out = res.stdout
    assert out.startswith("# Lemon Squeezy migration readiness report")
    assert "2027-03-31** (95 days left)" in out
    assert "| Live subscriptions to move | 7 |" in out
    assert "| License keys at risk if not preserved | 7 |" in out
    assert "| Activations to carry over | 16 |" in out
    assert "https://marginlumen.com/migrate/lemon-squeezy/" in out
    assert "duplicate license key strings" in out


def test_json_report_is_structured_and_matches_markdown():
    res = run_cli("examples", "--as-of", "2026-12-26", "--json")
    assert res.returncode == 0, res.stderr
    rep = json.loads(res.stdout)
    assert rep["schema_version"] == "1.0"
    assert rep["days_until_shutdown"] == 95
    assert rep["subscriptions"]["total"] == 9
    assert rep["subscriptions"]["active_or_live"] == 7
    assert rep["subscriptions"]["live_paid_by_paypal"] == 2
    assert rep["subscriptions"]["by_status"] == {
        "active": 3, "cancelled": 1, "expired": 2, "on_trial": 1, "past_due": 1, "paused": 1,
    }
    k = rep["license_keys"]
    assert k["total"] == 9
    assert k["at_risk_if_not_preserved"] == 7
    assert k["expired"] == 1
    assert k["disabled"] == 1
    assert k["duplicate_key_strings"] == 1
    assert k["activations_above_limit"] == 1
    assert rep["products"]["rows"] == 5
    assert rep["webhooks"]["count"] == 10
    assert rep["webhooks"]["inferred_from_exports"] is True
    assert rep["estimate"]["estimated_hours"] > 0
    assert rep["recommendation"]["recommended"] in {"paddle", "dodo", "creem"}
    assert rep["help"]["packages_usd"] == {"migration_pr": 299, "subscriptions_signing_secret_cutover": 599, "dual_track_license_key_verification": 799}
    kinds = {f["file"]: f["kind"] for f in rep["inputs"]}
    assert kinds == {"license_keys.csv": "license_keys", "products.json": "products", "subscriptions.json": "subscriptions"}


def test_explicit_flags_and_events_file():
    res = run_cli(
        "--subscriptions", "examples/subscriptions.json",
        "--license-keys", "examples/license_keys.csv",
        "--products", "examples/products.json",
        "--events-file", "examples/webhook_events.txt",
        "--country", "tw", "--stripe-eligible", "no",
        "--as-of", "2026-12-26", "--json",
    )
    assert res.returncode == 0, res.stderr
    rep = json.loads(res.stdout)
    assert rep["webhooks"]["inferred_from_exports"] is False
    assert rep["webhooks"]["count"] == 8
    caveats = " ".join(rep["recommendation"]["caveats"])
    assert "TW" in caveats
    assert "not eligible for Stripe Managed Payments" in caveats


def test_out_dir_writes_both_reports(tmp_path):
    res = run_cli("examples", "--as-of", "2026-12-26", "--out-dir", str(tmp_path / "out"))
    assert res.returncode == 0, res.stderr
    md = (tmp_path / "out" / "migration-report.md").read_text()
    js = json.loads((tmp_path / "out" / "migration-report.json").read_text())
    assert "## Checklist" in md
    assert js["subscriptions"]["active_or_live"] == 7


def test_fail_on_risk_exit_code():
    res = run_cli("examples", "--as-of", "2026-12-26", "--json", "--fail-on-risk")
    assert res.returncode == 3


def test_missing_file_returns_2():
    res = run_cli("does-not-exist.json")
    assert res.returncode == 2
    assert "file not found" in res.stderr


def test_invalid_json_returns_2(tmp_path):
    bad = tmp_path / "subscriptions.json"
    bad.write_text("{not json")
    res = run_cli(str(bad))
    assert res.returncode == 2
    assert "not valid JSON" in res.stderr


def test_no_inputs_is_usage_error():
    res = run_cli()
    assert res.returncode == 2


def test_version_flag():
    res = run_cli("--version")
    assert res.returncode == 0
    assert "ls-migrate-audit" in res.stdout


def test_library_build_report_direct():
    from datetime import date
    rep = audit.build_report(
        [(EX / "subscriptions.json", None)],
        as_of=date(2027, 3, 31),
        country=None,
        stripe_eligible="unknown",
        needs_mor=True,
        events=None,
    )
    assert rep["days_until_shutdown"] == 0
    assert rep["license_keys"]["total"] == 0
