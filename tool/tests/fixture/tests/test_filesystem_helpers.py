"""Edge: 'system' appears only inside 'filesystem'. Not a label under the whole-word rule."""
from fixture_app import files


def test_filesystem_helper(tmp_path):
    assert files.write_report(tmp_path / "f.txt", "ok") == 2
