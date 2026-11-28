"""Export filenames stay under the Windows path limit (2026-11-28: two 260-char paths broke a laptop checkout)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ops"))
import work  # noqa: E402

LONG = "BL-20260911-" + "X" * 160


def test_short_ids_are_unchanged():
    assert work._export_slug("PI-20261120-H58PIBEE-0002") == "PI-20261120-H58PIBEE-0002"


def test_long_ids_are_capped_and_stay_unique():
    s = work._export_slug(LONG)
    assert len(s) <= work.EXPORT_SLUG_MAX + 9
    assert s != work._export_slug(LONG + "Y")  # same prefix, different id: digest differs
    assert work._export_slug(LONG) == s  # deterministic
