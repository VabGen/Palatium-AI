"""``tests/repro`` holds evidence, not gates — never collected by a directory walk.

A repro documents a defect and is allowed to be **red**: that is the point of writing it
first. CI runs ``pytest tests`` (``scripts/ci_quality.py``), so a red file here would turn
the gate red for a reason unrelated to the change under review. Collection is therefore
disabled for the whole directory; an explicit file argument still runs (that is how a repro
is demonstrated):

    uv run pytest tests/repro/repro_clear_memory_scope.py -q

Once a repro is fixed it is promoted to ``tests/unit`` (the gated copy), and this file stays
in ``tests/repro`` as the narrative/evidence — see ``docs/hardening/MASTER_PLAN.md`` §3.1
(P1-1, error sanitizer).
"""

from __future__ import annotations

# Relative to this directory. ``*.py`` also covers a helper that happens to be named
# ``test_*`` by accident; a repro is never a dependency of the product suite.
collect_ignore_glob = ["*.py"]
