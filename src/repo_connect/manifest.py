"""Org-scoped pub/sub topology manifest (TOML)."""

from __future__ import annotations

import json
import re
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .event import EventError, validate_topic

DEFAULT_API_URL = "https://api.github.com"

_OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class ManifestError(ValueError):
    """Raised when a repo-connect topology manifest is invalid."""


def _validate_owner(owner: str) -> str:
    if not isinstance(owner, str) or not _OWNER_RE.match(owner):
        raise ManifestError(f"invalid GitHub owner {owner!r}")
    return owner


def _validate_repo_name(name: str) -> str:
    if not isinstance(name, str) or name in (".", "..") or not _REPO_RE.match(name):
        raise ManifestError(f"invalid GitHub repository name {name!r}")
    return name


@dataclass(frozen=True)
class RepoRef:
    """A GitHub repository, resolved under the manifest's org by default."""

    owner: str
    name: str

    def __post_init__(self) -> None:
        _validate_owner(self.owner)
        _validate_repo_name(self.name)

    @classmethod
    def parse(cls, value: str, *, default_owner: str) -> RepoRef:
        """Parse ``repo`` (using ``default_owner``) or explicit ``owner/repo``."""
        if not isinstance(value, str) or not value:
            raise ManifestError("repository reference must be a non-empty string")
        if value.count("/") > 1:
            raise ManifestError(
                f"invalid repository reference {value!r}: expected repo or owner/repo"
            )
        if "/" in value:
            owner, name = value.split("/", 1)
            if not owner:
                raise ManifestError(f"invalid repository reference {value!r}")
        else:
            owner, name = default_owner, value
        return cls(owner=owner, name=name)

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"

    def __str__(self) -> str:
        return self.full_name


@dataclass(frozen=True)
class Topic:
    name: str
    subscribers: tuple[RepoRef, ...]
    schema: Mapping[str, Any] | None = field(default=None)

    def __post_init__(self) -> None:
        validate_topic(self.name)
        if not self.subscribers:
            raise ManifestError(f"topic {self.name!r} must have at least one subscriber")
        if len(set(self.subscribers)) != len(self.subscribers):
            raise ManifestError(f"topic {self.name!r} has duplicate subscribers")
        if self.schema is not None and not isinstance(self.schema, Mapping):
            raise ManifestError(f"topic {self.name!r} schema must be a table/object")


@dataclass(frozen=True)
class Topology:
    """The manifest: one org and its topics mapped to subscriber repos."""

    org: str
    topics: Mapping[str, Topic]

    def __post_init__(self) -> None:
        _validate_owner(self.org)
        for key, topic in self.topics.items():
            if key != topic.name:
                raise ManifestError(
                    f"topic mapping key {key!r} does not match topic name {topic.name!r}"
                )

    @property
    def topic_names(self) -> tuple[str, ...]:
        return tuple(self.topics)

    def subscribers_for(self, topic: str) -> tuple[RepoRef, ...]:
        try:
            return self.topics[topic].subscribers
        except KeyError:
            known = ", ".join(self.topics) or "(none)"
            raise ManifestError(f"unknown topic {topic!r}; known topics: {known}") from None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Topology:
        if not isinstance(data, Mapping):
            raise ManifestError("manifest must be a TOML table")
        unknown = set(data) - {"org", "topics"}
        if unknown:
            raise ManifestError(f"unknown top-level manifest keys: {', '.join(sorted(unknown))}")
        org = data.get("org")
        if not isinstance(org, str) or not org:
            raise ManifestError("manifest requires a non-empty 'org' string")
        _validate_owner(org)
        raw_topics = data.get("topics", [])
        if not isinstance(raw_topics, list):
            raise ManifestError("'topics' must be an array of tables ([[topics]])")

        topics: dict[str, Topic] = {}
        for index, item in enumerate(raw_topics):
            if not isinstance(item, Mapping):
                raise ManifestError(f"topics[{index}] must be a table")
            unknown_topic_keys = set(item) - {"name", "subscribers", "schema"}
            if unknown_topic_keys:
                raise ManifestError(
                    f"topics[{index}] has unknown keys: "
                    f"{', '.join(sorted(unknown_topic_keys))}"
                )
            name = item.get("name")
            if not isinstance(name, str):
                raise ManifestError(f"topics[{index}].name must be a string")
            try:
                validate_topic(name)
            except EventError as exc:
                raise ManifestError(str(exc)) from exc
            if name in topics:
                raise ManifestError(f"duplicate topic {name!r}")
            raw_subscribers = item.get("subscribers")
            if not isinstance(raw_subscribers, list) or not raw_subscribers:
                raise ManifestError(f"topic {name!r} requires a non-empty 'subscribers' array")
            subscribers: list[RepoRef] = []
            for raw_repo in raw_subscribers:
                if not isinstance(raw_repo, str):
                    raise ManifestError(f"topic {name!r} subscriber must be a repository string")
                subscribers.append(RepoRef.parse(raw_repo, default_owner=org))
            raw_schema = item.get("schema")
            if raw_schema is not None and not isinstance(raw_schema, Mapping):
                raise ManifestError(
                    f"topic {name!r} schema must be an inline table/object"
                )
            schema = dict(raw_schema) if isinstance(raw_schema, Mapping) else None
            topics[name] = Topic(
                name=name, subscribers=tuple(subscribers), schema=schema
            )
        return cls(org=org, topics=topics)

    @classmethod
    def from_toml(cls, text: str) -> Topology:
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ManifestError(f"invalid TOML: {exc}") from exc
        return cls.from_dict(data)

    @classmethod
    def load(cls, path: str | Path) -> Topology:
        manifest_path = Path(path)
        try:
            text = manifest_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ManifestError(f"cannot read manifest {manifest_path}: {exc}") from exc
        return cls.from_toml(text)

    @classmethod
    def from_github(
        cls,
        repo: str,
        path: str = "repo-connect.toml",
        ref: str = "main",
        *,
        token: str | None = None,
        api_url: str = DEFAULT_API_URL,
        timeout: float = 30.0,
    ) -> Topology:
        """Fetch and parse a manifest file from a GitHub repository."""
        if not isinstance(repo, str) or repo.count("/") != 1:
            raise ManifestError(
                f"manifest repository {repo!r} must be in owner/repo form"
            )
        owner, name = repo.split("/", 1)
        _validate_owner(owner)
        _validate_repo_name(name)
        if not isinstance(path, str) or not path:
            raise ManifestError("manifest path must be a non-empty string")
        if not isinstance(ref, str) or not ref:
            raise ManifestError("manifest ref must be a non-empty string")
        encoded_owner = urllib.parse.quote(owner, safe="")
        encoded_name = urllib.parse.quote(name, safe="")
        encoded_path = urllib.parse.quote(path.lstrip("/"), safe="/")
        encoded_ref = urllib.parse.quote(ref, safe="")
        url = (
            f"{api_url.rstrip('/')}/repos/{encoded_owner}/{encoded_name}"
            f"/contents/{encoded_path}?ref={encoded_ref}"
        )
        headers = {
            "Accept": "application/vnd.github.raw+json",
            "User-Agent": "repo-connect",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", errors="replace").strip()
            except Exception:  # pragma: no cover - defensive around error body reads
                body = ""
            detail = body
            try:
                parsed = json.loads(body)
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, dict) and isinstance(parsed.get("message"), str):
                detail = parsed["message"]
            raise ManifestError(
                f"cannot fetch manifest {owner}/{name}:{path}@{ref}: "
                f"GitHub API returned {exc.code}: {detail or exc.reason}"
            ) from exc
        except urllib.error.URLError as exc:
            raise ManifestError(
                f"cannot fetch manifest {owner}/{name}:{path}@{ref}: request failed: {exc.reason}"
            ) from exc
        except OSError as exc:
            raise ManifestError(
                f"cannot fetch manifest {owner}/{name}:{path}@{ref}: request failed: {exc}"
            ) from exc
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ManifestError(
                f"manifest {owner}/{name}:{path}@{ref} is not valid UTF-8: {exc}"
            ) from exc
        return cls.from_toml(text)
