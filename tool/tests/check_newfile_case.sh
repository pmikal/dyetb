#!/bin/sh
# Warm cache, then commits that add a new module: the warm cache must not hide the new file from
# the map. Compared each time with a check that uses no cache.
#   a. the commit adds fixture_app/extra.py and imports it from fixture_app/__init__.py, with no new
#      test: only existing tests that import the package run its lines, at import;
#   b. a tool registry, the shape that hid lines from a warm cache on a large repo: the package
#      registers each tool module it imports, and an existing test calls every registered tool. The
#      commit adds a tool module and one import line in the package's __init__.py, which tests run
#      only at import. The existing test runs the new tool, so its file must be mapped again.
# Runs inside the dyetb-tool image: check_newfile_case.sh OUT (the fixture mounted at /fixture).
set -u
O=$1; mkdir -p "$O"
sh /h/fixture_repo.sh /tmp/nf >/dev/null
cd /tmp/nf
# a: before the warm-up nothing changes; the commit adds extra.py and imports it from the package
python -m dyetb warm --quiet --json "$O/warm.json" > "$O/warm.txt"; echo "warm exit $?" >> "$O/warm.txt"
cat > fixture_app/extra.py <<'PY'
"""Added by the new-file case."""
LIMIT = 3
NAMES = ("low", "mid", "high")


def grade(n):
    if n < LIMIT:
        return NAMES[0]
    return NAMES[2]
PY
printf 'from . import extra  # noqa: F401\n' >> fixture_app/__init__.py
git add fixture_app; git commit -qm "add extra.py, imported by the package"
python -m dyetb check --quiet --base HEAD~1 --json "$O/a-warm.json" > "$O/a-warm.txt"
python -m dyetb check --quiet --no-cache --base HEAD~1 --json "$O/a-cold.json" > "$O/a-cold.txt"
# b: a tool registry. The package registers each tool module it imports; an existing test calls
# every registered tool. The commit adds a tool module and one import line in the package.
git reset -q --hard HEAD~1; rm -rf .dyetb
mkdir -p fixture_app/tools
cat > fixture_app/tools/__init__.py <<'PY'
"""Tool registry: each tool module registers its class when imported."""
REGISTRY = {}


def register(cls):
    REGISTRY[cls.name] = cls
    return cls


from . import base_tool  # noqa: E402,F401
PY
cat > fixture_app/tools/base_tool.py <<'PY'
from . import register


@register
class BaseTool:
    name = "base"

    def spec(self):
        return {"name": self.name}
PY
cat > tests/test_tools.py <<'PY'
from fixture_app import tools


def test_every_tool_has_a_spec():
    for name, cls in tools.REGISTRY.items():
        assert cls().spec()["name"] == name
PY
git add fixture_app tests; git commit -qm "tool registry with one tool"
python -m dyetb warm --quiet --json "$O/warm-b.json" > "$O/warm-b.txt"; echo "warm exit $?" >> "$O/warm-b.txt"
cat > fixture_app/tools/extra_tool.py <<'PY'
from . import register


@register
class ExtraTool:
    name = "extra"

    def spec(self):
        width = len(self.name) + 1
        return {"name": self.name, "width": width}
PY
printf 'from . import extra_tool  # noqa: E402,F401\n' >> fixture_app/tools/__init__.py
git add fixture_app; git commit -qm "add a second tool"
python -m dyetb check --quiet --base HEAD~1 --json "$O/b-warm.json" > "$O/b-warm.txt"
python -m dyetb check --quiet --no-cache --base HEAD~1 --json "$O/b-cold.json" > "$O/b-cold.txt"
python /h/check_newfile_case.py "$O"
