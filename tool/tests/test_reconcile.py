import json

from dyetb import reconcile
from dyetb.cli import main
from dyetb.observe import digest


def pull(n, merged=False):
    return dict(number=n, created_at="2026-03-10T00:00:00Z", head={"sha": str(n)},
                merged_at="2026-03-11T00:00:00Z" if merged else None)


def test_missing_revisions_and_retries():
    def row(pr, head, status="complete"):
        return dict(pr_id=digest(f"org/proj#{pr}")[:24], revision_id=digest(str(head))[:24],
                    status=status, judged=int(status == "complete"))
    result = reconcile.reconcile("org/proj", [pull(1), pull(2, True), pull(3), pull(4), pull(5)],
                                 [row(1, 1), row(1, 1), row(2, 0), row(4, 4, "nothing_judged"),
                                  row(5, 5, "sampled_out")])
    assert result["counts"] == dict(opened=5, merged=1, any_observation=4, head_observed=3,
                                    head_with_verdict=1, head_completed=1, head_sampled_out=1,
                                    missing_pr=1, missing_head=1, merged_missing_head=1)
    assert len(result["gaps"]) == 2


def test_reconcile_all_missing(tmp_path, monkeypatch):
    pages = iter([[pull(i) for i in range(100)], [pull(99), pull(100), dict(pull(101), created_at="2025-12-01T00:00:00Z")]])
    monkeypatch.setattr(reconcile, "gh", lambda *args: next(pages))
    dest = tmp_path / "inventory.json"
    assert main(["reconcile", str(tmp_path), "--since", "2026-03-01", "--repo", "org/proj",
                 "--json", str(dest)]) == 1
    assert json.loads(dest.read_text())["counts"]["missing_pr"] == 101
    assert "org/proj" not in dest.read_text()
