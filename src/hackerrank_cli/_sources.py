"""Prepare local sources before handing them to the SDK."""

import stat
from collections.abc import Generator, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from shutil import copyfile, copymode
from tempfile import TemporaryDirectory

from pathspec import GitIgnoreSpec


def validate_path(*, path: Path) -> None:
    """Reject symlinks in the path and its ancestors before resolving
    it.
    """
    for component in (path, *path.parents):
        if component.name.casefold() == ".git":
            msg = f"Git metadata cannot be uploaded: {component}"
            raise ValueError(msg)
        if component.is_symlink():
            msg = f"Symbolic links are not supported: {component}"
            raise ValueError(msg)


@dataclass(frozen=True, kw_only=True)
class _IgnoreRule:
    """A rule set together with the directory it applies to."""

    directory: Path
    spec: GitIgnoreSpec


def _rules(*, directory: Path) -> list[_IgnoreRule]:
    """Read one directory's ignore rules without following symlinks."""
    ignore_file = directory / ".gitignore"
    if ignore_file.is_symlink():
        validate_path(path=ignore_file)
    if ignore_file.is_file():
        return [
            _IgnoreRule(
                directory=directory,
                spec=GitIgnoreSpec.from_lines(
                    lines=ignore_file.read_text(encoding="utf-8").splitlines(),
                ),
            ),
        ]
    return []


def _inherited_rules(
    *,
    directory: Path,
) -> list[_IgnoreRule] | None:
    """Inherit rules from the nearest Git root, or start at the source."""
    for candidate in (directory, *directory.parents):
        if (candidate / ".git").exists():
            bases = [directory]
            while bases[-1] != candidate:
                bases.append(bases[-1].parent)
            rules: list[_IgnoreRule] = []
            for base in reversed(bases):
                if _is_ignored(path=base, rules=rules, suffix="/"):
                    return None
                rules.extend(_rules(directory=base))
            return rules
    return _rules(directory=directory)


def _is_ignored(
    *,
    path: Path,
    rules: Sequence[_IgnoreRule],
    suffix: str,
) -> bool:
    """Apply the last matching rule from the deepest matching ignore
    file.
    """
    ignored = False
    for rule in rules:
        match = rule.spec.check_file(
            file=path.relative_to(rule.directory).as_posix() + suffix
        )
        if match.include is not None:
            ignored = match.include
    return ignored


def require_regular_file(*, path: Path) -> None:
    """Reject devices, pipes, and other special files before reading."""
    if not stat.S_ISREG(path.stat().st_mode):
        msg = f"Only regular files are supported: {path}"
        raise ValueError(msg)


def selected_files(
    *, directory: Path, excludes: tuple[str, ...]
) -> list[Path]:
    """Select regular files using layered Git ignores and final exclusions."""
    exclusion_spec = GitIgnoreSpec.from_lines(lines=excludes)

    def walk(*, parent: Path, rules: list[_IgnoreRule]) -> Iterator[Path]:
        """Traverse selected directories without following links."""
        for path in sorted(parent.iterdir()):
            if path.name.casefold() == ".git":
                continue
            is_directory = path.is_dir()
            suffix = "/" if is_directory else ""
            relative = path.relative_to(directory).as_posix() + suffix
            if exclusion_spec.match_file(file=relative):
                continue
            if _is_ignored(path=path, rules=rules, suffix=suffix):
                continue
            validate_path(path=path)
            if is_directory:
                yield from walk(
                    parent=path, rules=[*rules, *_rules(directory=path)]
                )
            else:
                require_regular_file(path=path)
                yield path.relative_to(directory)

    inherited = _inherited_rules(directory=directory)
    if inherited is None:
        return []
    return list(walk(parent=directory, rules=inherited))


def _explicit_files(
    *, directory: Path, includes: tuple[Path, ...]
) -> list[Path]:
    """Validate exact file paths before using them to stage a project."""
    if len(includes) != len(set(includes)):
        msg = "Duplicate --include paths."
        raise ValueError(msg)
    for relative in includes:
        if relative.anchor != "" or ".." in relative.parts:
            msg = f"Expected a relative project file path: {relative}"
            raise ValueError(msg)
        path = directory / relative
        validate_path(path=path)
        if not path.is_file():
            msg = f"Project file must be a regular file: {relative}"
            raise ValueError(msg)
    return sorted(includes)


@dataclass(frozen=True, kw_only=True)
class PreparedSource:
    """Validated bytes or an isolated directory for ZIP preparation."""

    contents: bytes
    directory: Path | None
    files: tuple[str, ...]
    file_mode: int


@contextmanager
def prepare_source(
    *,
    directory: Path | None,
    file: Path | None,
    excludes: tuple[str, ...],
    includes: tuple[Path, ...],
) -> Generator[PreparedSource]:
    """Read or stage everything before allowing a network mutation."""
    if file is not None:
        validate_path(path=file.absolute())
        if not file.is_file():
            msg = f"Not a regular file: {file}"
            raise ValueError(msg)
        # Preserve source bytes, including non-UTF-8 files.
        contents = file.read_bytes()
        yield PreparedSource(
            contents=contents,
            directory=None,
            files=(str(object=file),),
            file_mode=file.stat().st_mode,
        )
        return
    if directory is None:
        msg = "Provide exactly one of --directory or --file."
        raise ValueError(msg)
    validate_path(path=directory.absolute())
    directory = directory.resolve(strict=True)
    if not directory.is_dir():
        msg = f"Not a directory: {directory}"
        raise ValueError(msg)
    files = (
        _explicit_files(directory=directory, includes=includes)
        if len(includes) > 0
        else selected_files(directory=directory, excludes=excludes)
    )
    if len(files) == 0:
        msg = "No files selected for upload."
        raise ValueError(msg)
    with TemporaryDirectory(prefix="hackerrank-cli-") as temporary:
        staged = Path(temporary).resolve() / "project"
        staged.mkdir()
        for relative in files:
            source = directory / relative
            validate_path(path=source)
            target = staged / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            # Never dereference a symlink introduced after selection.
            # Validate the copied path before packaging its bytes.
            _ = copyfile(src=source, dst=target, follow_symlinks=False)
            validate_path(path=target)
            copymode(src=source, dst=target, follow_symlinks=False)
        yield PreparedSource(
            contents=b"",
            directory=staged,
            files=tuple(path.as_posix() for path in files),
            file_mode=0,
        )
