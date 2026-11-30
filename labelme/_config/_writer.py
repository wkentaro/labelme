from __future__ import annotations

import contextlib
import os
import re
import stat
import tempfile
import time
from collections.abc import Sequence
from io import StringIO
from pathlib import Path
from typing import Final

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.comments import CommentedSeq
from ruamel.yaml.error import YAMLError

from .._core import _yaml
from ._migration import migrate_config
from ._shape_color import validate_shape_color

_here = Path(__file__).resolve().parent

_DEFAULT_CONFIG: Final = _yaml.safe_load(
    stream=(_here / "default_config.yaml").read_text(encoding="utf-8")
)


def _default_value(*, key_path: Sequence[str]) -> object:
    node: object = _DEFAULT_CONFIG
    for key in key_path:
        if not isinstance(node, dict) or key not in node:
            raise ValueError(f"Unknown config key: {'.'.join(key_path)}")
        node = node[key]
    return node


def _assign(*, doc: CommentedMap, key_path: Sequence[str], value: object) -> None:
    node = doc
    for key in key_path[:-1]:
        if key in node and not isinstance(node[key], dict):
            raise ValueError(
                f"Config key {'.'.join(key_path)!r} conflicts with a "
                f"non-mapping value at {key!r}"
            )
        if key not in node:
            node[key] = CommentedMap()
        node = node[key]
    if isinstance(value, list):
        # emit lists inline ([1, 2, 3]) to match default_config.yaml's style
        value = CommentedSeq(value)
        value.fa.set_flow_style()
    node[key_path[-1]] = value


def _prune(*, doc: CommentedMap, key_path: Sequence[str]) -> None:
    head, *rest = key_path
    if head not in doc:
        return
    if not rest:
        del doc[head]
        return
    if not isinstance(doc[head], dict):
        return
    _prune(doc=doc[head], key_path=rest)
    if len(doc[head]) == 0:
        del doc[head]


def _atomic_write(*, config_file: Path, content: str) -> None:
    # Windows cannot represent POSIX modes, so preservation is POSIX-only.
    try:
        existing_mode = (
            None if os.name == "nt" else stat.S_IMODE(config_file.stat().st_mode)
        )
    except FileNotFoundError:
        existing_mode = None

    fd, tmp = tempfile.mkstemp(
        dir=config_file.parent, prefix=f"{config_file.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        if existing_mode is not None:
            os.chmod(tmp, existing_mode)
        os.replace(tmp, config_file)
    except BaseException:
        os.unlink(tmp)
        raise
    _sweep_stale_temporary_files(config_file=config_file)


def _sweep_stale_temporary_files(*, config_file: Path) -> None:
    # A killed save leaves its uniquely named temporary file behind, and no
    # later save reuses the name. Best effort: it must never fail a save.
    # The pattern is the name mkstemp gives this Config File's temporary files.
    pattern = re.compile(re.escape(config_file.name) + r"\.[a-z0-9_]{8}\.tmp")
    # Far longer than any save, so a file another process is writing stays.
    STALE_AGE_SECONDS: Final = 60 * 60
    cutoff = time.time() - STALE_AGE_SECONDS
    with contextlib.suppress(OSError), os.scandir(config_file.parent) as entries:
        for entry in entries:
            if not pattern.fullmatch(entry.name):
                continue
            with contextlib.suppress(OSError):
                if (
                    entry.is_file(follow_symlinks=False)
                    and entry.stat(follow_symlinks=False).st_mtime < cutoff
                ):
                    os.unlink(entry.path)


def reset_config(*, config_file: Path) -> Path:
    fd, backup = tempfile.mkstemp(
        dir=config_file.parent, prefix=f"{config_file.name}.", suffix=".bak"
    )
    # Copy before clearing so a failed backup never loses the original.
    with os.fdopen(fd, "wb") as f:
        f.write(config_file.read_bytes())
    _atomic_write(config_file=config_file, content="")
    return Path(backup)


def _comment_lines(*, text: str) -> str:
    return "".join(
        line if line.endswith("\n") else f"{line}\n"
        for line in text.splitlines(keepends=True)
        if line.lstrip().startswith("#")
    )


def set_overrides(
    *, config_file: Path, overrides: Sequence[tuple[Sequence[str], object]]
) -> None:
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.indent(mapping=2, sequence=4, offset=2)
    text = config_file.read_text(encoding="utf-8") if config_file.exists() else ""
    try:
        doc = yaml.load(text)
    except YAMLError as error:
        raise ValueError(f"Could not read the Config File: {error}") from error
    # A file of comments parses to nothing, so the dump below cannot carry them.
    is_comment_only = doc is None and bool(text.strip())
    if doc is None:
        doc = CommentedMap()
    if not isinstance(doc, CommentedMap):
        raise ValueError("The Config File must contain a mapping of settings")
    writes_shape_color = any(
        key_path and key_path[0] == "shape_color" for key_path, _value in overrides
    )
    migrate_config(config_from_yaml=doc)

    # All overrides mutate the in-memory doc before the single write below, so a
    # bad key anywhere in the batch leaves the file untouched (all-or-nothing).
    for key_path, value in overrides:
        if not key_path:
            raise ValueError("key_path must not be empty")
        if value == _default_value(key_path=key_path):
            _prune(doc=doc, key_path=key_path)
        else:
            _assign(doc=doc, key_path=key_path, value=value)

    if writes_shape_color and "shape_color" in doc:
        validate_shape_color(config=doc["shape_color"])

    if doc:
        buffer = StringIO()
        yaml.dump(doc, buffer)
        content = buffer.getvalue()
        if is_comment_only:
            content = _comment_lines(text=text) + content
    else:
        # ruamel dumps an emptied mapping as "{}", so keep the comments by hand.
        content = _comment_lines(text=text)
    _atomic_write(config_file=config_file, content=content)
