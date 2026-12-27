"""Which agent skills a cloud session can load, as far as this computer shows.

Claude Code: a cloud session does not read ``~/.claude/skills``. It loads skills
turned on in the claude.ai account and skills committed to the repository's
``.claude/skills`` (https://code.claude.com/docs/en/skills, checked 2026-12-25).
Sneck cannot see the account, only the copies Claude Code has already synced
to this computer, so an answer that depends on the account says so.

Codex: the docs say project repository skills in ``.agents/skills`` are
available in cloud tasks, while personal local skills do not sync
(https://learn.chatgpt.com/docs/build-skills, checked 2026-12-27). A pushed
project copy is still reported broken, not reaching, because openai/codex#52266
(open since 2026-10-08, reproduced 2026-12-22) reports repository skills are not
auto-discovered, though Codex can read the file when told its path.

Grok Build (formerly Cursor): ``~/.cursor/skills`` stays local unless Sync
Skills for Cloud Agents is on, which Sneck cannot see; synced personal skills
load only in Cloud Agents started by the user, not automation runs.
``~/.agents/skills`` is not copied. Repository ``.cursor/skills`` and
``.agents/skills`` copies reach cloud tasks (https://docs.grok.com/build/agents-window/skills,
checked 2026-12-27).

Nothing here writes, uploads or contacts a server.
"""

from __future__ import annotations

import os
import subprocess  # nosec B404 - one read-only call to a trusted Git with a bounded argv.
from pathlib import Path

from . import backup_sync, hygiene_plugins, paths
from .file_reads import read_regular_file
from .report_text import bounded_text
from .tree_hash import MAX_SOURCE_FILE_BYTES

SOURCE = "https://code.claude.com/docs/en/skills"
CODEX_SOURCE = "https://learn.chatgpt.com/docs/build-skills"
CODEX_ISSUE = "https://github.com/openai/codex/issues/52266"
CODEX_ISSUE_OPENED = "2026-10-08"
CODEX_ISSUE_REPRODUCED = "2026-12-22"
CURSOR_SOURCE = "https://docs.grok.com/build/agents-window/skills"
SOURCES = {"claude-code": SOURCE, "codex": CODEX_SOURCE, "cursor": CURSOR_SOURCE}
CLOUD_CONSUMERS = frozenset(SOURCES)
STATUSES = ("reaches", "not_pushed", "local_only", "unknown")
CODEX_STATUSES = ("reported_broken", "not_pushed", "local_only", "unknown")
CURSOR_STATUSES = STATUSES
MAX_NAMES = 50
_ACCOUNT = "your claude.ai account"
_GIT_TIMEOUT = 5.0
_PATHS_PER_CALL = 100
_MAX_LINKS = 20
_LINK_MODE = "120000"


def _git_env() -> dict[str, str]:
    """No inherited repository, no prompt and no transport.

    A partial clone may ask its remote for a missing object, and the project's
    own configuration names the program that does so. An untrusted project must
    not start one, so no protocol is allowed at all.
    """
    environment = {key: value for key, value in backup_sync._git_environment().items()
                   if not key.startswith("GIT_") or key in backup_sync._GIT_ENV_OVERRIDES}
    environment.update(GIT_ALLOW_PROTOCOL="none", GIT_NO_LAZY_FETCH="1", GIT_LITERAL_PATHSPECS="1")
    return environment


def _tree_modes(root: Path, ref: str, wanted: list[str]) -> dict[str, str] | None:
    """``{path: mode}`` for the wanted paths recorded in *ref*; ``None`` if Git can't say."""
    try:
        git = backup_sync._trusted_git()
    except backup_sync.BackupSyncError:
        return None
    modes: dict[str, str] = {}
    for start in range(0, len(wanted), _PATHS_PER_CALL):
        command = [git, "-C", str(root), "--no-optional-locks", *backup_sync._git_config_arguments(),
                   "ls-tree", "-z", "--full-tree", ref, "--", *wanted[start:start + _PATHS_PER_CALL]]
        try:
            result = subprocess.run(  # nosec B603 - trusted executable, fixed argv, no shell.
                command, capture_output=True, timeout=_GIT_TIMEOUT, env=_git_env(), check=False)
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        for row in result.stdout.split(b"\0"):
            head, tab, name = row.partition(b"\t")
            if tab:
                modes[os.fsdecode(name)] = head.split(b" ", 1)[0].decode("ascii", "replace")
    return modes


def _git_root(folder: Path) -> Path | None:
    for candidate in (folder, *folder.parents):
        if os.path.lexists(candidate / ".git"):
            return candidate
    return None


def _needed_paths(root: Path, document: Path) -> dict[str, bool] | None:
    """Repository paths a clone needs for *document*: ``{path: is_link}``.

    Follows links the way a checkout would. ``None`` when a link leaves the
    repository, because a clone then holds a link to nothing.
    """
    try:
        rest = list(document.relative_to(root).parts)
    except ValueError:
        return None
    needed: dict[str, bool] = {}
    current, links = root, 0
    while rest:
        part = rest.pop(0)
        if part == "..":
            if current == root:
                return None
            current = current.parent
            continue
        step = current / part
        try:
            target = os.readlink(step) if step.is_symlink() else None
        except OSError:
            return None
        if target is None:
            current = step
            continue
        links += 1  # counted per step: a link to itself is one path for ever
        if links > _MAX_LINKS or os.path.isabs(target):
            return None
        needed[step.relative_to(root).as_posix()] = True
        rest = [piece for piece in Path(target).parts if piece != "."] + rest
    needed[current.relative_to(root).as_posix()] = False
    return needed


def _holds(modes: dict[str, str], needed: dict[str, bool]) -> bool:
    return all(path in modes and (modes[path] == _LINK_MODE) == is_link
               for path, is_link in needed.items())


def git_states(folders: list[Path]) -> dict[Path, str]:
    """``pushed``, ``committed``, ``absent``, ``outside`` or ``unknown`` for project skill folders."""
    states: dict[Path, str] = {}
    by_root: dict[Path, dict[Path, dict[str, bool]]] = {}
    for folder in folders:
        root = _git_root(folder.parent)
        if root is None:
            states[folder] = "absent"
            continue
        needed = _needed_paths(root, folder / "SKILL.md")
        if needed is None:
            states[folder] = "outside"
        else:
            by_root.setdefault(root, {})[folder] = needed
    for root, group in by_root.items():
        wanted = sorted({path for needed in group.values() for path in needed})
        head = _tree_modes(root, "HEAD", wanted)
        # Unborn or detached branches and branches never pushed have no upstream.
        upstream = _tree_modes(root, "@{upstream}", wanted) if head is not None else None
        for folder, needed in group.items():
            if head is None:
                states[folder] = "unknown"
            elif upstream is not None and _holds(upstream, needed):
                states[folder] = "pushed"
            else:
                states[folder] = "committed" if _holds(head, needed) else "absent"
    return states


def _add_synced_skill(folder: Path, base: Path, accounts: dict[str, dict[str, Path]],
                      unreadable: set[str]) -> None:
    inside = folder.relative_to(base).parts
    accounts.setdefault(inside[0] if len(inside) > 1 else "", {})[folder.name] = folder
    try:
        read_regular_file(folder / "SKILL.md", MAX_SOURCE_FILE_BYTES)
    except (OSError, ValueError):
        unreadable.add(folder.name)


def account_skills(home=None, project=None) -> dict:
    """Skills Claude Code has synced from claude.ai: ``{"known", "all", "some", "unreadable"}``.

    ``known`` is false when nothing was synced here, syncing is off, or the
    folder could not be read, so a missing name proves nothing. ``some`` holds
    names present for only one of several synced accounts; ``unreadable`` names
    synced documents that could not be read as a regular file.
    """
    base, folders, complete = hygiene_plugins.synced_skill_folders(
        home if home is not None else paths.home_dir(), project)
    accounts: dict[str, dict[str, Path]] = {}
    unreadable: set[str] = set()
    for folder in folders:
        _add_synced_skill(folder, base, accounts, unreadable)
    every = {name: folder for group in accounts.values() for name, folder in group.items()}
    shared = {name for name in every if all(name in group for group in accounts.values())}
    return {
        "known": bool(every) and complete,
        "all": {name: every[name] for name in shared - unreadable},
        "some": set(every) - shared,
        "unreadable": unreadable,
    }


def status_for(name: str, states: list[str], account: dict) -> str:
    """One status for a skill name from its project copies and the synced account."""
    if "pushed" in states or name in account["all"]:
        return "reaches"
    if "committed" in states:
        return "not_pushed"
    uncertain = account["some"] | set(account.get("unreadable", ()))
    if "unknown" in states or name in uncertain or not account["known"]:
        return "unknown"
    return "local_only"


def _differs(left: Path, right: Path) -> bool:
    """True only when both documents were read; a pipe or an oversized file proves nothing."""
    try:
        first, second = (read_regular_file(folder / "SKILL.md", MAX_SOURCE_FILE_BYTES)
                         for folder in (left, right))
    except (OSError, ValueError):
        return False
    return first != second


_FIX = f"Turn it on in {_ACCOUNT}, or commit it to the project’s .claude/skills folder and push"


def _reach_text(name: str, personal: list[Path], states: list[str], account: dict) -> tuple[str, str, str | None]:
    if "pushed" in states:
        return "Reaches the cloud", (
            "This project’s copy is committed and pushed, so a cloud session on this branch "
            "gets the pushed version"), None
    synced = account["all"][name]
    text = f"{_ACCOUNT.capitalize()} had it on at the last sync, so cloud sessions get that copy"
    if any(_differs(folder, synced) for folder in personal):
        return "Another copy reaches", f"{text}. It differs from the copy in your own Claude folder", (
            f"Update the copy in {_ACCOUNT} if the cloud should use your own version")
    return "Reaches the cloud", text, None


def _account_unknown_text(account: dict, name: str) -> str:
    if name in account.get("unreadable", ()):
        return "The synced copy of this skill on this computer can’t be read, so Sneck can’t tell whether your account has it"
    if name in account["some"]:
        return "Several claude.ai accounts have synced here and only some have this skill"
    return "Cloud sessions don’t read this computer’s skill folders. No complete claude.ai sync was found here, so Sneck can’t tell whether your account has this skill"


def _unknown_text(states: list[str], account: dict, name: str) -> str:
    if "unknown" in states:
        return "Sneck couldn’t read this project’s Git history, so it can’t tell whether the copy is committed"
    return _account_unknown_text(account, name)


def _local_text(states: list[str]) -> str:
    if "outside" in states:
        return "This project’s copy links outside its Git repository, so a cloud session can’t follow it"
    if states:
        return "This project’s copy isn’t committed to Git, so a cloud session doesn’t get it"
    return ("Cloud sessions don’t read your own Claude folder, and this skill wasn’t in the last "
            "claude.ai sync")


def describe(name: str, personal: list[Path], project: list[Path], *, home=None,
             project_root=None) -> tuple[str, str, str, str | None]:
    """``(state, word, text, fix)`` for one skill on the "Why isn’t it running?" page."""
    states = list(git_states(project).values())
    account = account_skills(home, project_root)
    status = status_for(name, states, account)
    if status == "reaches":
        word, text, fix = _reach_text(name, personal, states, account)
        return ("ok" if fix is None else "info"), word, text, fix
    if status == "not_pushed":
        return "info", "Not pushed yet", (
            "This project’s copy is committed on this computer, but Sneck found no pushed branch "
            "that has it"), "Push the branch you use in the cloud"
    if status == "unknown":
        return "unknown", "Can’t tell", _unknown_text(states, account, name), None
    return "info", "Won’t reach the cloud", _local_text(states), _FIX


_CODEX_BUG_TEXT = (
    "Codex documents that project skills in .agents/skills are available in cloud tasks, "
    f"but openai/codex#52266 ({CODEX_ISSUE}, opened {CODEX_ISSUE_OPENED}, "
    f"reproduced {CODEX_ISSUE_REPRODUCED}) reports cloud tasks don’t auto-discover them; "
    "Codex can still read the file when told its path"
)
_CODEX_FIX = "Copy it into the project’s .agents/skills folder, then commit and push it"
_CURSOR_PERSONAL_UNKNOWN = (
    "Your own ~/.cursor/skills copy stays local unless Sync Skills for Cloud Agents is on in "
    "Settings → Agents, and Sneck can’t see that setting. Synced personal skills load only in "
    "Cloud Agents you start yourself, not in automation runs"
)
_CURSOR_FIX = (
    "Turn on Sync Skills for Cloud Agents, or put a copy in the project’s .cursor/skills folder "
    "and commit and push it"
)


def codex_status(states: list[str]) -> str:
    """One cloud status for a Codex skill from its project repository copy states."""
    if "pushed" in states:
        return "reported_broken"
    if "committed" in states:
        return "not_pushed"
    if "unknown" in states:
        return "unknown"
    return "local_only"


def describe_codex(name: str, personal: list[Path], project: list[Path], *,
                   project_root=None) -> tuple[str, str, str, str | None]:
    """``(state, word, text, fix)`` for one Codex skill in cloud tasks."""
    states = list(git_states(project).values()) if project else []
    status = codex_status(states)
    if status == "reported_broken":
        return ("warn", "Documented, but reported broken", _CODEX_BUG_TEXT,
                "Check it in a cloud task; mention its path if Codex doesn’t find it")
    if status == "not_pushed":
        return ("info", "Not pushed yet",
                "This project’s .agents/skills copy is committed on this computer, but Sneck found no pushed "
                "branch that has it", "Push the branch you use in cloud tasks")
    if status == "unknown":
        return ("unknown", "Can’t tell",
                "Sneck couldn’t read this project’s Git history, so it can’t tell whether the "
                ".agents/skills copy is committed", None)
    if states:
        text = ("This project’s .agents/skills copy links outside its Git repository, so a cloud task "
                "can’t follow it" if "outside" in states else
                "This project’s .agents/skills copy isn’t committed to Git, so a cloud task doesn’t get it")
        return "info", "Won’t reach the cloud", text, "Commit and push the branch you use in cloud tasks"
    if personal:
        return ("info", "Won’t reach the cloud",
                "Codex cloud tasks don’t read your local skill folders, so this skill is only on this computer",
                _CODEX_FIX)
    return ("info", "Won’t reach the cloud",
            "Sneck found no copy of this skill in the project’s .agents/skills folder or your own skill folders",
            _CODEX_FIX)


def codex_cloud_section(personal: list[str], project: list[tuple[str, Path]], *, scope: str,
                        project_root=None, project_observed: bool | None = None,
                        complete: bool = True) -> dict:
    """The doctor report's summary for every Codex skill name."""
    section: dict = {"version": 1, "consumer": "codex", "source": CODEX_SOURCE,
                     "writes_nothing": True, "issue": CODEX_ISSUE,
                     "issue_opened": CODEX_ISSUE_OPENED,
                     "issue_reproduced": CODEX_ISSUE_REPRODUCED}
    if scope not in {"codex", "agents", "all"}:
        return {**section, "state": "unavailable",
                "reason": "needs the codex, agents or all scope"}
    states = git_states([folder for _name, folder in project]) if project else {}
    by_name: dict[str, list[str]] = {name: [] for name in personal}
    for name, folder in project:
        by_name.setdefault(name, []).append(states[folder])
    groups: dict[str, list[str]] = {status: [] for status in CODEX_STATUSES}
    for name in sorted(by_name):
        groups[codex_status(by_name[name])].append(name)
    observed = project_root is not None if project_observed is None else bool(project_observed)
    return {
        **section,
        "state": "observed" if observed and complete else "partial",
        "project_observed": observed,
        "project_complete": bool(complete),
        "counts": {status: len(names) for status, names in groups.items()},
        "names": {status: [bounded_text(name, 128) for name in names[:MAX_NAMES]]
                  for status, names in groups.items()},
        "total": len(by_name),
    }


def cursor_status(states: list[str], has_personal_cursor: bool) -> str:
    """One cloud status for a Grok Build skill from project states and ~/.cursor/skills."""
    if "pushed" in states:
        return "reaches"
    if "committed" in states:
        return "not_pushed"
    if "unknown" in states or has_personal_cursor:
        return "unknown"
    return "local_only"


def describe_cursor(name: str, personal_cursor: list[Path], personal_local: list[Path],
                    project: list[Path], *, project_root=None) -> tuple[str, str, str, str | None]:
    """``(state, word, text, fix)`` for one Grok Build (Cursor) skill in cloud agents."""
    states = list(git_states(project).values()) if project else []
    if "pushed" in states:
        return ("ok", "Reaches the cloud",
                "This project’s copy is committed and pushed, so a cloud task on this branch gets the "
                "pushed version", None)
    if "committed" in states:
        return ("info", "Not pushed yet",
                "This project’s copy is committed on this computer, but Sneck found no pushed branch "
                "that has it", "Push the branch you use in cloud tasks")
    if "unknown" in states:
        return ("unknown", "Can’t tell",
                "Sneck couldn’t read this project’s Git history, so it can’t tell whether the copy is committed",
                None)
    if personal_cursor:
        text = _CURSOR_PERSONAL_UNKNOWN
        if states:
            text += ". This project’s copy isn’t committed and pushed yet"
        return "unknown", "Can’t tell", text, _CURSOR_FIX
    if states:
        text = ("This project’s copy links outside its Git repository, so a cloud task can’t follow it"
                if "outside" in states else
                "This project’s copy isn’t committed to Git, so a cloud task doesn’t get it")
        return "info", "Won’t reach the cloud", text, (
            "Commit the skill to the repository and push the branch you use in cloud tasks")
    if personal_local:
        return ("info", "Won’t reach the cloud",
                "Grok Build’s cloud docs use the project’s .cursor/skills or .agents/skills folder; "
                "it doesn’t copy ~/.agents/skills or other local folders, so this copy stays off cloud agents",
                "Put it in the project’s .cursor/skills folder and commit and push it")
    return ("info", "Won’t reach the cloud",
            "Sneck found no copy of this skill in the project’s .cursor/skills or .agents/skills folder, "
            "or in ~/.cursor/skills",
            "Put it in the project’s .cursor/skills folder and commit and push it")


def cursor_cloud_section(personal_cursor: list[str], personal_local: list[str],
                         project: list[tuple[str, Path]], *, scope: str,
                         project_root=None, project_observed: bool | None = None,
                         complete: bool = True) -> dict:
    """The doctor report's summary for every Grok Build (Cursor) skill name."""
    section: dict = {"version": 1, "consumer": "cursor", "source": CURSOR_SOURCE,
                     "writes_nothing": True}
    if scope not in {"cursor", "agents", "all"}:
        return {**section, "state": "unavailable",
                "reason": "needs the cursor, agents or all scope"}
    states = git_states([folder for _name, folder in project]) if project else {}
    cursor_names = set(personal_cursor)
    by_name: dict[str, list[str]] = {name: [] for name in [*personal_cursor, *personal_local]}
    for name, folder in project:
        by_name.setdefault(name, []).append(states[folder])
    groups: dict[str, list[str]] = {status: [] for status in CURSOR_STATUSES}
    for name in sorted(by_name):
        groups[cursor_status(by_name[name], name in cursor_names)].append(name)
    observed = project_root is not None if project_observed is None else bool(project_observed)
    return {
        **section,
        "state": "observed" if observed and complete else "partial",
        "project_observed": observed,
        "project_complete": bool(complete),
        "counts": {status: len(names) for status, names in groups.items()},
        "names": {status: [bounded_text(name, 128) for name in names[:MAX_NAMES]]
                  for status, names in groups.items()},
        "total": len(by_name),
    }


def cloud_reach_section(personal: list[str], project: list[tuple[str, Path]], *, scope: str,
                        home=None, project_root=None) -> dict:
    """The doctor report's summary for every Claude Code skill name."""
    section: dict = {"version": 1, "consumer": "claude-code", "source": SOURCE, "writes_nothing": True}
    if scope not in {"claude-code", "all"}:
        return {**section, "state": "unavailable", "reason": "needs the claude-code scope or all scopes"}
    account = account_skills(home, project_root)
    states = git_states([folder for _name, folder in project])
    by_name: dict[str, list[str]] = {name: [] for name in [*personal, *account["all"], *account["some"], *account.get("unreadable", ())]}
    for name, folder in project:
        by_name.setdefault(name, []).append(states[folder])
    groups: dict[str, list[str]] = {status: [] for status in STATUSES}
    for name in sorted(by_name):
        groups[status_for(name, by_name[name], account)].append(name)
    return {
        **section,
        "state": "observed" if account["known"] else "partial",
        "account_sync_seen": account["known"],
        "counts": {status: len(names) for status, names in groups.items()},
        "names": {status: [bounded_text(name, 128) for name in names[:MAX_NAMES]]
                  for status, names in groups.items()},
        "total": len(by_name),
    }


__all__ = ["CLOUD_CONSUMERS", "CODEX_ISSUE", "CODEX_ISSUE_OPENED", "CODEX_ISSUE_REPRODUCED",
           "CODEX_SOURCE", "CODEX_STATUSES", "CURSOR_SOURCE", "CURSOR_STATUSES", "SOURCE",
           "SOURCES", "STATUSES", "account_skills", "cloud_reach_section", "codex_cloud_section",
           "codex_status", "cursor_cloud_section", "cursor_status", "describe", "describe_codex",
           "describe_cursor", "git_states", "status_for"]
