"""Recipe -> docker image."""
import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import tempfile
import tomllib
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from bitecheck.sandbox import read_output, run

UV = "0.11.32"
ROUNDS = 12  # builds tried, each adding the source-only packages the last one asked for
# when each Python came out; 3.7 is the oldest there is an image for here
PYTHONS = {"3.8": "2019-10-14", "3.9": "2020-10-05", "3.10": "2021-10-04", "3.11": "2022-10-24",
           "3.12": "2023-10-02", "3.13": "2024-10-07", "3.14": "2025-10-07"}
log = logging.getLogger(__name__)


class Unbuildable(Exception):
    pass


@dataclass(frozen=True)
class Recipe:
    python: str
    pandas: str
    requires: tuple[str, ...]
    date: str  # newest upload allowed
    from_source: tuple[str, ...] = ()
    build_requires: tuple[str, ...] = ()
    prepare: tuple[tuple[str, ...], ...] = ()
    path: tuple[str, ...] = (".",)
    env: tuple[tuple[str, str], ...] = ()


def python_for(requires_python: str | None, date: str) -> str:
    """The newest Python out by `date` that the project allows, else 3.7."""
    try:
        allowed = SpecifierSet(requires_python or "")
    except InvalidSpecifier:
        log.warning("ignored requires-python %r", requires_python)
        allowed = SpecifierSet()
    for python, released in reversed(PYTHONS.items()):
        if released <= date and allowed.contains(f"{python}.99"):  # images hold the last patch
            return python
    return "3.7"


# the first pandas with wheels for the next Python, and the newest Python before it
WHEELS = (("0.25.3", "3.7"), ("1.1.4", "3.8"), ("1.3.3", "3.9"), ("1.5.0", "3.10"), ("2.1.1", "3.11"),
          ("2.2.3", "3.12"), ("2.3.3", "3.13"))


def recipe_for(project: Path, date: str, pandas: str | None = None) -> Recipe:
    """What to install to run `project`. Its files are untrusted: only plain requirements are kept."""
    # shortcut: pins and --pandas only; read lock files when a user needs it
    declared, requires_python = _declared(project)
    python = python_for(requires_python, date)
    target = {"python_version": python, "python_full_version": f"{python}.99", "sys_platform": "linux",
              "platform_system": "Linux", "os_name": "posix"}
    requires, pins = [], set()
    for requirement in declared:
        if canonicalize_name(requirement.name) != "pandas":
            requires.append(str(requirement))
        elif not requirement.marker or requirement.marker.evaluate(target):
            pins |= {s.version for s in requirement.specifier if s.operator == "==" and "*" not in s.version}
            if requirement.extras:
                requires.append(f"pandas[{','.join(sorted(requirement.extras))}]")
    if pandas is None:
        if len(pins) != 1:
            found = f"pandas is pinned to {' and '.join(sorted(pins))}" if pins else "no pandas==X pin"
            raise Unbuildable(f"{found} in requirements*.txt or pyproject.toml; pass --pandas X")
        pandas = pins.pop()
    newest = next((version for below, version in WHEELS if Version(pandas) < Version(below)), python)
    python = min(python, newest, key=Version)
    path = ("src", ".") if (project / "src").is_dir() else (".",)
    return Recipe(python, pandas, tuple(dict.fromkeys(requires)), date, path=path)


def _declared(project: Path) -> tuple[list[Requirement], str | None]:
    """The project's plain requirements, and its requires-python."""
    root = project.resolve()

    def read(path: Path) -> str:
        # a link could lead anywhere on the host, and these names would be sent to the package index
        if not (path.is_file() and path.resolve().is_relative_to(root)):
            return ""
        raw = path.read_bytes()
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        return raw.decode(encoding, errors="replace")

    lines = []  # (file name, requirement text)
    for path in sorted(project.glob("requirements*.txt")):
        for line in read(path).splitlines():
            line = re.sub(r"(^|\s)#.*", "", line)  # a comment
            line = re.split(r"\s--|\\$", line)[0].strip()  # options such as --hash, and continuations
            if line:
                lines.append((path.name, line))
    requires_python = None
    try:
        table = tomllib.loads(read(project / "pyproject.toml")).get("project", {})
        lines += [("pyproject.toml", str(line)) for line in table.get("dependencies", [])]
        requires_python = table.get("requires-python")
    except tomllib.TOMLDecodeError as error:
        log.warning("ignored pyproject.toml: %s", error)

    declared = []
    for source, line in lines:
        if requirement := _requirement(line):
            declared.append(requirement)
        else:
            log.warning("ignored %r in %s: not a plain requirement", line, source)
    return declared, requires_python


def _requirement(line: str) -> Requirement | None:
    """`line` as a requirement for a package on the index, or None.

    A marker string can hold nearly anything. A line break in one, U+2028 say, would start a new line
    of requirements.txt, and pip reads a word starting with `-` as an option.
    """
    if not line.isprintable() or any(word.startswith("-") for word in line.split()):
        return None
    try:
        requirement = Requirement(line)
    except InvalidRequirement:
        return None
    return None if requirement.url else requirement


def dockerfile(recipe: Recipe) -> tuple[str, str]:
    """The Dockerfile and requirements.txt that build `recipe`."""
    return _files(recipe, {}, _old(recipe.pandas))


def _old(pandas: str) -> bool:
    """Whether to install with pip: uv rejects the metadata of pandas 0.x."""
    try:
        return Version(pandas) < Version("1.0")
    except InvalidVersion:
        raise Unbuildable(f"not a pandas version: {pandas!r}") from None


def _files(recipe: Recipe, built: dict[str, str], pip: bool) -> tuple[str, str]:
    """`dockerfile`, with the versions of the packages built from source so far."""
    requirements = [f"pandas=={recipe.pandas}", "pytest", "coverage", *recipe.requires,
                    *(f"{name}=={version}" for name, version in built.items())]
    slim = not (recipe.prepare or recipe.from_source or built)  # the full image has a compiler
    return _dockerfile(recipe.python, recipe.date, slim=slim, pip=pip), _lines(requirements)


def _dockerfile(python: str, date: str, *, slim: bool, pip: bool) -> str:
    if not re.fullmatch(r"3\.[0-9]{1,2}", python):
        raise Unbuildable(f"not a Python version: {python!r}")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date):
        raise Unbuildable(f"not a date: {date!r}")
    proxied = os.environ.get("BITECHECK_CA_BUNDLE")
    trust = ["COPY ca.crt /ca.crt", "ENV PIP_CERT=/ca.crt SSL_CERT_FILE=/ca.crt"] if proxied else []
    uv_stage = ["FROM python:3.12-slim AS uv", *trust, f"RUN pip install --no-cache-dir uv=={UV}"]
    if pip:  # no date cutoff: such a recipe has to pin what matters
        install = "RUN pip install --no-cache-dir --only-binary :all: --find-links /wheels -r /reqs.txt"
    else:  # wheels built here have no upload date, so uv lets them past the cutoff
        install = ("RUN uv pip install --system --only-binary :all: --find-links /wheels "
                   f"--exclude-newer {date}T23:59:59Z --exclude-newer-package pandas=2100-01-01 -r /reqs.txt")
    lines = [
        *([] if pip else uv_stage),
        f"FROM python:{python}{'-slim' if slim else ''}",
        *trust,
        *([] if pip else ["COPY --from=uv /usr/local/bin/uv /usr/local/bin/uv"]),
        "COPY wheels/ /wheels/",
        "COPY requirements.txt /reqs.txt",
        install,
    ]
    return "".join(f"{line}\n" for line in lines)


def _lines(requirements: list[str]) -> str:
    """A requirements.txt of plain requirements only."""
    for line in requirements:
        if not _requirement(line):
            raise Unbuildable(f"not a plain requirement: {line!r}")
    return "".join(f"{line}\n" for line in requirements)


def swap(freeze: list[str], pandas: str) -> list[str]:
    """`freeze` with pandas pinned to `pandas`."""
    return [f"pandas=={pandas}" if _name(line) == "pandas" else line for line in freeze]


def _name(line: str) -> str | None:
    requirement = _requirement(line)
    return canonicalize_name(requirement.name) if requirement else None


def image(recipe: Recipe) -> str:
    """The tag of an image that holds `recipe`'s dependencies, built the first time it is asked for."""
    return _image(recipe, _old(recipe.pandas))


def fixed_image(recipe: Recipe, buggy: str, pandas: str) -> str:
    """An image with the packages of `buggy`, but `pandas` for its pandas."""
    frozen = swap(_freeze(buggy), pandas)
    listed = {_name(line) for line in frozen}
    unlisted = tuple(line for line in recipe.requires if _name(line) not in listed)  # pip, setuptools
    fixed = replace(recipe, pandas=pandas, requires=(*frozen, *unlisted))
    pip = _old(recipe.pandas)  # what pip chose with no date cutoff, uv would refuse under one
    try:
        return _image(fixed, pip)
    except Unbuildable:  # the fixed pandas may need another numpy
        others = tuple(line for line in fixed.requires if _name(line) != "numpy")
        numpy = tuple(line for line in recipe.requires if _name(line) == "numpy")
        return _image(replace(fixed, requires=(*others, *numpy)), pip)


def _image(recipe: Recipe, pip: bool) -> str:
    tag = _tag(repr(recipe), *_files(recipe, {}, pip))
    if _exists(tag):
        return tag
    with _scratch() as context:
        wheels = context / "wheels"
        wheels.mkdir()
        built: dict[str, str] = {}
        wanted = list(recipe.from_source)
        for _ in range(ROUNDS):
            built.update(_from_source(spec, recipe, wheels) for spec in wanted)
            error = _docker_build(tag, context, *_files(recipe, built, pip))
            if error is None:
                return tag
            # uv names the packages it found no wheel for. pandas is not one to compile.
            named = map(canonicalize_name, re.findall(r"Wheels are required for `([^`]+)`", error))
            limits = {_name(line): line for line in recipe.requires}
            wanted = [limits.get(name, name) for name in dict.fromkeys(named)
                      if name not in built and name != "pandas"]
            if not wanted:
                break
    raise Unbuildable(f"could not build the environment:\n{error}")


def _tag(*parts: str) -> str:
    return "bitecheck:" + hashlib.sha256("\0".join(parts).encode()).hexdigest()[:24]


def _exists(tag: str) -> bool:
    return subprocess.run(["docker", "image", "inspect", tag], capture_output=True, check=False).returncode == 0


def _docker_build(tag: str, context: Path, text: str, requirements: str) -> str | None:
    """Build `context` into `tag`. None, or the end of the log of a build that failed."""
    (context / "Dockerfile").write_text(text)
    (context / "requirements.txt").write_text(requirements)
    (context / "wheels").mkdir(exist_ok=True)
    command = ["docker", "build", "--progress=plain", "--tag", tag]
    if bundle := os.environ.get("BITECHECK_CA_BUNDLE"):
        shutil.copy(bundle, context / "ca.crt")
        command += ["--network", "host", "--build-arg", "HTTPS_PROXY"]  # a proxy may listen on this host
    result = subprocess.run([*command, str(context)], capture_output=True, text=True, errors="replace",
                            check=False)
    if result.returncode == 0:
        return None
    return (result.stdout + result.stderr).split("\n------\n")[0][-3000:]  # without the Dockerfile excerpt


@contextlib.contextmanager
def _scratch():
    """A private folder. What an untrusted build leaves in it must not crash the caller."""
    folder = Path(tempfile.mkdtemp(prefix="bitecheck-"))
    try:
        yield folder
    finally:  # shutil.rmtree runs out of stack on a deep tree; rm does not
        subprocess.run(["rm", "-rf", "--", str(folder)], capture_output=True, check=False)


def _from_source(spec: str, recipe: Recipe, wheels: Path) -> tuple[str, str]:
    """Build the newest source release of `spec` by the recipe's date into `wheels`."""
    with _scratch() as folder:
        name, sdist = _download(spec, recipe.date, folder)
        return name, _wheel(_builder(recipe), name, sdist, wheels)


def _builder(recipe: Recipe) -> str:
    """An image with a compiler and build tools, to turn source releases into wheels."""
    text = _dockerfile(recipe.python, recipe.date, slim=False, pip=False)
    requirements = _lines(["pip", "setuptools<70", "wheel", "cython<3", *recipe.build_requires])
    tag = _tag(text, requirements)
    if not _exists(tag):
        with _scratch() as context:
            if error := _docker_build(tag, context, text, requirements):
                raise Unbuildable(f"could not install the build tools:\n{error}")
    return tag


def _download(spec: str, date: str, folder: Path) -> tuple[str, Path]:
    """The package name, and its source archive fetched into `folder`. Downloading runs none of it."""
    limit = _requirement(spec)
    if not limit:
        raise Unbuildable(f"not a plain requirement: {spec!r}")
    name = canonicalize_name(limit.name)
    releases = json.loads(_fetch(f"https://pypi.org/pypi/{name}/json"))["releases"]
    found = [file for version, files in releases.items() for file in files
             if file["packagetype"] == "sdist" and not file["yanked"] and file["upload_time"][:10] <= date
             and re.fullmatch(r"[0-9.]+(\.post[0-9]+)?", version) and limit.specifier.contains(version)]
    if not found:
        raise Unbuildable(f"no source release of {spec} by {date}")
    file = max(found, key=lambda file: file["upload_time"])
    data = _fetch(file["url"])
    if hashlib.sha256(data).hexdigest() != file["digests"]["sha256"]:
        raise Unbuildable(f"{file['filename']} does not match PyPI's hash")
    sdist = folder / Path(file["filename"]).name
    sdist.write_bytes(data)
    return name, sdist


def _fetch(url: str) -> bytes:
    trusted = ssl.create_default_context(cafile=os.environ.get("BITECHECK_CA_BUNDLE"))
    try:
        with urllib.request.urlopen(url, context=trusted, timeout=90) as response:
            return response.read()
    except OSError as error:
        raise Unbuildable(f"could not download {url}: {error}") from None


def _wheel(builder: str, name: str, sdist: Path, wheels: Path) -> str:
    """Build `sdist` into `wheels` and return the version. Building runs its code: sandbox, offline."""
    with _scratch() as folder:
        src, out = folder / "src", folder / "out"
        src.mkdir()
        out.mkdir()
        shutil.copyfile(sdist, src / sdist.name)
        src.chmod(0o755)  # the sandbox's user has to read these
        (src / sdist.name).chmod(0o644)
        result = run(builder, ["python", "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
                               "--no-cache-dir", "--wheel-dir", "/out", f"/src/{sdist.name}"],
                     src=src, out=out, seconds=1800, env={"HOME": "/tmp"})
        # read_output takes regular files only: a link here would copy a file of the host's
        made = {path.name: data for path in out.glob("*.whl")
                if (data := read_output(out, path.name, limit=500_000_000)) is not None}
    if len(made) != 1:
        raise Unbuildable(f"building {sdist.name} from source failed:\n{_printable(result.log)}")
    filename, data = made.popitem()
    try:
        project, version, *_ = parse_wheel_filename(filename)
    except ValueError:
        project = None
    if project != name:  # the package's own code chose this name; it must not stand in for another
        raise Unbuildable(f"building {sdist.name} made {filename!r}, not a wheel of {name}")
    (wheels / filename).write_bytes(data)
    return str(version)


def _printable(log: str) -> str:
    """The end of a log that package code wrote to, without what could drive the reader's terminal."""
    return "".join(c for c in log[-2000:] if c.isprintable() or c == "\n")


def _freeze(tag: str) -> list[str]:
    """The packages installed in `tag`, as pip freeze lists them."""
    with _scratch() as folder:
        src, out = folder / "src", folder / "out"
        src.mkdir()
        out.mkdir()
        result = run(tag, ["sh", "-c", "pip freeze > /out/freeze.txt"], src=src, out=out, seconds=300)
        listed = read_output(out, "freeze.txt")
    if result.code or listed is None:
        raise Unbuildable(f"could not list the packages of {tag}:\n{_printable(result.log)}")
    return [line for line in listed.decode(errors="replace").splitlines() if _requirement(line)]
