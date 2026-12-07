from pathlib import Path

import pytest

from uvcron.task import check_task

EXAMPLES = sorted((Path(__file__).parents[2] / "examples" / "tasks").glob("*.py"))


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_example_passes_check(path):
    result = check_task(path)
    assert result.errors == [] and result.warnings == []
