"""packages/pytest-imnot: the example of its README runs as written, and it accepts this version of imnot."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent.parent
PACKAGE = ROOT / "packages" / "pytest-imnot"


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in text.split("."))


def test_the_readme_example_runs(pytester):
    readme = (PACKAGE / "README.md").read_text(encoding="utf-8")
    partner_yaml = re.search(r"```yaml\n(.*?)```", readme, re.S).group(1)
    client, test = re.findall(r"```python\n(.*?)```", readme, re.S)
    pytester.makeini("[pytest]\n")
    pytester.makepyfile(my_client=client, test_my_client=test)
    folder = pytester.path / "partners" / "harbourpms"
    folder.mkdir(parents=True)
    (folder / "partner.yaml").write_text(partner_yaml, encoding="utf-8")
    pytester.runpytest_subprocess("-q").assert_outcomes(passed=1)


def test_it_needs_a_version_of_imnot_that_exists():
    package = tomllib.loads((PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    imnot = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    minimum = next(d for d in package["dependencies"] if d.startswith("imnot>=")).removeprefix("imnot>=")
    assert _version(minimum) <= _version(imnot["version"])
    assert package["requires-python"] == imnot["requires-python"]
