"""Lock the installed, verified Python dependency graph, including Linux greenlet."""

from importlib.metadata import distribution
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]


def closure(requirements):
    result, visited = {}, set()
    pending = [Requirement(line) for line in requirements if line and not line.startswith(("#", "-"))]
    while pending:
        requirement = pending.pop()
        key = (canonicalize_name(requirement.name), tuple(sorted(requirement.extras)))
        if key in visited:
            continue
        visited.add(key)
        package = distribution(requirement.name)
        result[key[0]] = f"{package.metadata['Name']}=={package.version}"
        for raw in package.requires or []:
            dependency = Requirement(raw)
            if dependency.marker is None or any(
                dependency.marker.evaluate({"extra": extra}) for extra in ["", *requirement.extras]
            ):
                pending.append(dependency)
    return result


runtime = closure((ROOT / "requirements.in").read_text().splitlines())
dev = closure((ROOT / "requirements-dev.in").read_text().splitlines())
(ROOT / "requirements.txt").write_text(
    "# Verified runtime dependency lock; regenerate with scripts/lock_dependencies.py\n"
    + "\n".join(runtime[k] for k in sorted(runtime))
    + "\n"
)
(ROOT / "requirements-dev.txt").write_text(
    "-r requirements.txt\n" + "\n".join(dev[k] for k in sorted(dev) if k not in runtime) + "\n"
)
