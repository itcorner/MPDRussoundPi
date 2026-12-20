"""Which parts of an installation a release changes (installer A6a, docs/plans/general_open_installer.md).

A part counts as changed only when its own files change between the installed commit
and the target commit, so a release that touches only tests, documentation or other
repository files offers no tooling or audio step:

- tooling: ``tool/``, ``ansible/``, the Compose files and the web requirements the
  tooling venv installs;
- audio and playback: ``mpdrussoundpi/`` (with its requirement files) and ``pyproject.toml``.

The images are compared by digest elsewhere (the updater's existing check).

The target commit comes from GitHub with ``git ls-remote``: on Stable the release tag
``v<version>`` (peeled), on Development the head of ``develop``. The files' identities
are git tree IDs, read from a small updater-owned cache repository that fetches only the
commits it needs, without file contents (``--depth=1 --filter=blob:none``). Nothing here
touches the tooling checkout or changes the installation.
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
from typing import Any, Callable

from mpdrussoundpi.common.imageregistry import SOURCE

REPOSITORY = SOURCE + ".git"
CACHE = Path("/var/lib/mpdrussoundpi-updater/source.git")
TOOLS = Path("/opt/mpdrussoundpi-deploy")
COMMIT = re.compile(r"[0-9a-f]{40}")
# A release or a release candidate: an installed candidate is looked up by its own tag
# (rc.1 acceptance, 2026-12-02: "The newest release has no version to look up").
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[0-9]+)?")
PARTS = {
    "tooling": ("tool", "ansible", "compose.dev.yml", "compose.gateway.yml", "web/requirements.txt"),
    "audio": ("mpdrussoundpi", "pyproject.toml"),
}
TIMEOUT = 60

Git = Callable[[list[str]], tuple[int, str]]


class PartsError(ValueError):
    """The parts could not be compared; nothing is concluded and nothing changed."""


def default_git(argv: list[str]) -> tuple[int, str]:
    result = subprocess.run(["git", *argv], capture_output=True, text=True, timeout=TIMEOUT, check=False,
                            env={"PATH": "/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0", "HOME": "/nonexistent"})
    return result.returncode, result.stdout


def target_commit(channel: str, version: str | None, *, git: Git = default_git) -> str:
    """The commit the channel's newest version is built from."""
    if channel == "stable":
        if not isinstance(version, str) or not VERSION.fullmatch(version):
            raise PartsError("The release has no version to look up")
        refs = [f"refs/tags/v{version}", f"refs/tags/v{version}^{{}}"]
    elif channel == "development":
        refs = ["refs/heads/develop"]
    else:
        raise PartsError("Unknown channel")
    code, output = git(["ls-remote", REPOSITORY, *refs])
    if code:
        raise PartsError("GitHub could not be asked for the newest commit")
    found = {ref: sha for sha, ref in (line.split("\t", 1) for line in output.splitlines() if "\t" in line)}
    # An annotated tag names a tag object; its peeled entry (^{}) names the commit.
    commit = found.get(refs[-1]) or found.get(refs[0])
    if commit is None or not COMMIT.fullmatch(commit):
        raise PartsError(f"GitHub has no {refs[0].removeprefix('refs/')} yet")
    return commit


def _cache(git: Git, cache: Path) -> None:
    if not (cache / "HEAD").exists():
        code, _ = git(["init", "--quiet", "--bare", str(cache)])
        if code:
            raise PartsError("The source cache could not be created")


def tree_ids(commit: str, *, git: Git = default_git, cache: Path = CACHE) -> dict[str, str | None]:
    """The tree or file ID of every part path at ``commit`` (None for a path that does not exist)."""
    if not COMMIT.fullmatch(commit):
        raise PartsError("Expected a full commit identifier")
    _cache(git, cache)
    base = ["--git-dir", str(cache)]
    code, _ = git(base + ["cat-file", "-e", f"{commit}^{{commit}}"])
    if code:
        code, _ = git(base + ["fetch", "--quiet", "--depth=1", "--filter=blob:none", "--no-tags", REPOSITORY, commit])
        if code:
            raise PartsError(f"Commit {commit[:7]} could not be fetched from GitHub")
    result: dict[str, str | None] = {}
    for paths in PARTS.values():
        for path in paths:
            code, output = git(base + ["rev-parse", "--verify", "--quiet", f"{commit}:{path}"])
            result[path] = output.strip() if code == 0 and COMMIT.fullmatch(output.strip()) else None
    return result


def compare(installed: dict[str, str | None], target_commit_: str, *, target_version: str | None,
            installed_versions: dict[str, str | None], git: Git = default_git, cache: Path = CACHE,
            contains: Callable[[str, str], bool] | None = None) -> dict[str, Any]:
    """Each part's installed and target commit, whether it changed, and the version to show.

    ``installed`` maps a part to its installed commit (None: the part is not installed, as an
    audio side that was never activated). ``installed_versions`` maps a part to its installed
    release version, if any. A part that did not change keeps its installed version on the page.

    ``contains(target, installed)`` says whether the target commit contains the installed one
    (sourcehistory.contains). A part whose installed commit the target does not contain is
    ``ahead``: the target is older (a development build after a switch to Stable) or on another
    line, and the parts never move backwards; like the images, they wait for a release that
    contains the installed build. Found 2026-12-01: without it, the switch to Stable installed
    the older v0.9.1 tooling, which could not read the deployment state.
    """
    target = tree_ids(target_commit_, git=git, cache=cache)
    parts: dict[str, Any] = {}
    for name, paths in PARTS.items():
        commit = installed.get(name)
        if commit is None:
            parts[name] = {"installed": None, "target": target_commit_, "changed": None,
                           "installed_version": None, "target_version": target_version, "state": "not_installed"}
            continue
        before = tree_ids(commit, git=git, cache=cache)
        changed = [path for path in paths if before[path] != target[path]]
        version = installed_versions.get(name)
        parts[name] = {
            "installed": commit, "target": target_commit_, "changed": bool(changed), "changed_paths": changed,
            "installed_version": version, "target_version": target_version if changed else version,
            "state": "changed" if changed else "unchanged",
        }
    if contains is not None:
        for part in parts.values():
            commit = part.get("installed")
            if commit and commit != target_commit_ and not contains(target_commit_, commit):
                part.update(state="ahead", changed=False, changed_paths=[], target_version=part.get("installed_version"))
    # The audio code comes from the tooling commit (installer Q1): new audio code needs the tooling
    # commit to move, even when the tooling's own files are unchanged.
    audio = parts["audio"]
    tooling = parts["tooling"]
    tooling["moves"] = (bool(tooling["changed"] or audio["changed"]) and tooling["installed"] != target_commit_
                        and tooling["state"] != "ahead")
    tooling["own_files_changed"] = bool(tooling["changed"])
    return parts


def installed_tooling(*, git: Git = default_git, tools: Path = TOOLS) -> str:
    code, output = git(["-C", str(tools), "rev-parse", "HEAD"])
    if code or not COMMIT.fullmatch(output.strip()):
        raise PartsError("The installed tooling commit could not be read")
    return output.strip()


def installed_audio(status: dict[str, Any]) -> str | None:
    """The commit of the committed audio deployment in the state store's status, if any."""
    from tool.deployment_state import AUDIO_CANDIDATE
    for record in (status.get("deployments") or {}).values():
        committed = (record or {}).get("committed") or {}
        candidate = (committed.get("selection") or {}).get("candidate") or {}
        if candidate.get("kind") == AUDIO_CANDIDATE:
            return candidate.get("revision")
    return None
