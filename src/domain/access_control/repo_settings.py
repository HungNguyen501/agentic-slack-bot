"""Which repository, branch and files the access-control pull requests use, read from the `config` block of an agent skill."""
from dataclasses import dataclass

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import RepoSettingsError


@dataclass(frozen=True)
class DataPlatformRepo:
    """The data-platform repository the flow edits (under the owner in `GithubConfigs`)."""

    name: str
    base_branch: str
    rules_path: str
    service_principals_path: str


def parse_repo_settings(skill_body: str) -> DataPlatformRepo:
    """Read the settings from the first ```config block of the skill's text, one `key: value` per line (blank lines and `#` lines are skipped).

    Raises:
        RepoSettingsError: The block is missing, has a line or key it does not know, lacks a key, holds a value that is not a plain
            repository name, branch or repository-relative path, or names one file for both paths.
    """
    values = _read_block(skill_body)
    for key in AccessControlConfigs.REPO_SETTINGS_KEYS:
        if not values.get(key):
            raise RepoSettingsError(AccessControlConfigs.REPO_SETTINGS_MISSING_KEY.format(key=key))

    patterns = {
        "repo": AccessControlConfigs.REPO_NAME_PATTERN,
        "base_branch": AccessControlConfigs.REPO_REF_PATTERN,
        "rules_path": AccessControlConfigs.REPO_FILE_PATH_PATTERN,
        "service_principals_path": AccessControlConfigs.REPO_FILE_PATH_PATTERN,
    }
    for key, pattern in patterns.items():
        value = values[key]
        if not pattern.match(value) or not _plain_components(value, is_ref=key == "base_branch"):
            raise RepoSettingsError(AccessControlConfigs.REPO_SETTINGS_BAD_VALUE.format(key=key, value=value))

    if values["rules_path"] == values["service_principals_path"]:
        # One file for both would have the second write of a service-principal approval replace the rule the first one appended.
        raise RepoSettingsError(AccessControlConfigs.REPO_SETTINGS_SAME_PATH.format(path=values["rules_path"]))

    return DataPlatformRepo(
        name=values["repo"],
        base_branch=values["base_branch"],
        rules_path=values["rules_path"],
        service_principals_path=values["service_principals_path"],
    )


def _plain_components(value: str, is_ref: bool) -> bool:
    """Whether a branch or path may be put in a GitHub URL as it is: no empty or dot components (so it can't climb out of its place or name
    a directory), and for a branch also the rules git itself applies to a ref (no component starting with a dot or ending in `.lock`, no
    trailing dot). A name git would refuse is caught here, before an approval has created anything."""
    parts = value.split("/")
    if any(not part or part in (".", "..") or ".." in part for part in parts):
        return False
    if is_ref:
        return not value.endswith(".") and not any(part.startswith(".") or part.endswith(".lock") for part in parts)
    return True


def _read_block(skill_body: str) -> dict[str, str]:
    """The `key: value` pairs of the first ```config block, with unknown keys and lines that are not a pair refused."""
    match = AccessControlConfigs.REPO_SETTINGS_FENCE.search(skill_body)
    if match is None:
        raise RepoSettingsError(AccessControlConfigs.REPO_SETTINGS_NO_BLOCK)

    values: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition(":")
        if not separator:
            raise RepoSettingsError(AccessControlConfigs.REPO_SETTINGS_BAD_LINE.format(line=line.strip()))
        key = key.strip()
        if key not in AccessControlConfigs.REPO_SETTINGS_KEYS:
            raise RepoSettingsError(AccessControlConfigs.REPO_SETTINGS_UNKNOWN_KEY.format(key=key))
        values[key] = value.strip()
    return values
