import json
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMPORTER = ROOT / "sql" / "import_license_keys.py"


def run_import(*args):
    return subprocess.run([sys.executable, str(IMPORTER), *args], capture_output=True, text=True, cwd=ROOT)


def test_import_preserves_keys_and_activation_counts(tmp_path):
    db = tmp_path / "bridge.sqlite"
    res = run_import("--db", str(db), "--license-keys", "examples/license_keys.csv")
    assert res.returncode == 0, res.stderr
    summary = json.loads(res.stdout)
    assert summary["keys_read"] == 9
    assert summary["keys_imported"] == 8
    assert summary["duplicate_key_strings_skipped"] == 1
    conn = sqlite3.connect(db)
    row = conn.execute(
        "SELECT license_key, status, instances_count, activation_limit, customer_email FROM license_key_bridge WHERE ls_license_key_id = '7002'"
    ).fetchone()
    assert row == ("8a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d", "active", 3, 3, "jack.wilson@example.com")
    valid = {r[0] for r in conn.execute("SELECT license_key FROM license_key_bridge_valid")}
    assert len(valid) == 6
    statuses = dict(conn.execute("SELECT status, COUNT(*) FROM license_key_bridge GROUP BY status").fetchall())
    assert statuses["expired"] == 1 and statuses["disabled"] == 1


def test_import_is_idempotent(tmp_path):
    db = tmp_path / "bridge.sqlite"
    run_import("--db", str(db), "--license-keys", "examples/license_keys.csv")
    res = run_import("--db", str(db), "--license-keys", "examples/license_keys.csv")
    assert json.loads(res.stdout)["bridge_total_keys"] == 8


def test_import_json_api_and_instances(tmp_path):
    keys = tmp_path / "license_keys.json"
    keys.write_text(json.dumps({"data": [
        {"type": "license-keys", "id": "1", "attributes": {"key": "k-1", "status": "active", "activation_limit": 2, "instances_count": 1, "disabled": 0}},
        {"type": "license-keys", "id": "2", "attributes": {"key_short": "XXXX-only", "status": "active"}},
    ]}))
    inst = tmp_path / "instances.json"
    inst.write_text(json.dumps({"data": [
        {"type": "license-key-instances", "id": "i1", "attributes": {"license_key_id": 1, "name": "MacBook", "created_at": "2026-01-01T00:00:00.000000Z"}},
        {"type": "license-key-instances", "id": "i2", "attributes": {"license_key_id": 99, "name": "orphan"}},
    ]}))
    db = tmp_path / "bridge.sqlite"
    res = run_import("--db", str(db), "--license-keys", str(keys), "--instances", str(inst))
    assert res.returncode == 0, res.stderr
    summary = json.loads(res.stdout)
    assert summary["keys_imported"] == 1
    assert summary["keys_skipped_missing_key_string"] == 1
    assert summary["instances_imported"] == 1
    assert summary["instances_skipped"] == 1
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT license_key, instance_name FROM license_key_bridge_instances").fetchall() == [("k-1", "MacBook")]


def test_dry_run_writes_nothing(tmp_path):
    db = tmp_path / "bridge.sqlite"
    res = run_import("--db", str(db), "--license-keys", "examples/license_keys.csv", "--dry-run")
    assert res.returncode == 0
    assert json.loads(res.stdout)["dry_run"] is True
    assert not db.exists()


def test_schema_is_portable_sql():
    sql = (ROOT / "sql" / "license_key_bridge.sql").read_text()
    assert "CREATE TABLE IF NOT EXISTS license_key_bridge" in sql
    assert "AUTOINCREMENT" not in sql.upper()
    assert "SERIAL" not in sql.upper()
