"""Scan persistence must survive runner replacement without overlapping sends."""
from pathlib import Path

import yaml


def test_scan_restores_and_persists_distinct_serialized_snapshots():
    workflow = yaml.safe_load(Path('.github/workflows/scan.yml').read_text())
    assert workflow['concurrency']['cancel-in-progress'] is False
    job = workflow['jobs']['scan']
    assert job['if'] == "github.ref == 'refs/heads/main'"
    steps = job['steps']
    restore = next(s for s in steps if s.get('uses') == 'actions/cache/restore@v4')
    save = next(s for s in steps if s.get('uses') == 'actions/cache/save@v4')
    scan = next(s for s in steps if s.get('id') == 'scan')
    assert steps.index(restore) < steps.index(scan) < steps.index(save)
    assert restore['with']['path'] == save['with']['path'] == 'earn_radar.db'
    assert restore['with']['key'] == save['with']['key']
    assert 'github.run_attempt' in save['with']['key']
    assert 'github.run_id' in save['with']['key']
    assert 'always()' in save['if']
    assert restore['with']['restore-keys'].strip().startswith('scan-db-v1-')
