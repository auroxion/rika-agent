"""Validated discovery and explicit activation for local ``SKILL.md`` workflows."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml

from desktop_store import DesktopStore
from resilience_kit import AiraError, ErrorCode

from .models import (
    ActivatedSkill,
    LoadedSkill,
    ShadowedSkill,
    SkillCatalog,
    SkillCatalogEntry,
    SkillMetadata,
    SkillScope,
)


_SKILL_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_MAX_BYTES = 64 * 1024
_MAX_BODY_CHARS = 24_000
_MAX_DISCOVERY_DEPTH = 4
_MAX_DISCOVERY_ENTRIES = 2_048
_MAX_DISCOVERY_SECONDS = 0.5
_MAX_RESOURCE_DEPTH = 3
_MAX_RESOURCE_ENTRIES = 128
_MAX_ACTIVE_SKILLS = 12
_MAX_ACTIVE_CONTEXT_CHARS = 48_000
MAX_CATALOG_SKILLS = 64
MAX_CATALOG_DESCRIPTION_CHARS = 120
_MAX_ACTIVATION_CAS_RETRIES = 4


class SkillRegistry:
    """Discover local Markdown skills and activate them explicitly per chat."""

    def __init__(
        self,
        store: DesktopStore,
        *,
        builtin_root: Path,
        user_root: Path | None = None,
    ) -> None:
        self._store = store
        self._builtin_root = builtin_root.expanduser().resolve()
        self._user_root = (user_root or (Path.home() / ".config" / "aira-desktop" / "skills")).expanduser().resolve()

    def discover(self, workspace_root: Path | None = None) -> tuple[SkillMetadata, ...]:
        """Return valid skills in deterministic precedence order without loading bodies."""
        discovered, _shadowed = self._discover_sources(workspace_root)
        return discovered

    def shadowing(self, workspace_root: Path | None = None) -> tuple[ShadowedSkill, ...]:
        """Report skill ids that a higher-precedence source replaced (finding K4)."""
        _discovered, shadowed = self._discover_sources(workspace_root)
        return shadowed

    def _discover_sources(
        self, workspace_root: Path | None
    ) -> tuple[tuple[SkillMetadata, ...], tuple[ShadowedSkill, ...]]:
        sources: list[tuple[Path, SkillScope]] = [
            (self._builtin_root, SkillScope.BUILTIN),
            (self._user_root, SkillScope.USER),
        ]
        if workspace_root is not None:
            sources.append((workspace_root.expanduser().resolve() / ".aira" / "skills", SkillScope.WORKSPACE))
        discovered: dict[str, SkillMetadata] = {}
        shadowed: list[ShadowedSkill] = []
        for root, scope in sources:
            for metadata in self._discover_source(root, scope):
                previous = discovered.get(metadata.skill_id)
                if previous is not None and previous.scope != metadata.scope:
                    shadowed.append(ShadowedSkill(metadata.skill_id, previous.scope, metadata.scope))
                discovered[metadata.skill_id] = metadata
        ordered = tuple(discovered[key] for key in sorted(discovered))
        return ordered, tuple(shadowed)

    def catalog(
        self,
        workspace_root: Path | None = None,
        *,
        max_skills: int = MAX_CATALOG_SKILLS,
        max_description_chars: int = MAX_CATALOG_DESCRIPTION_CHARS,
    ) -> SkillCatalog:
        """A bounded model-visible catalog: id plus one-line description (finding K1).

        Bodies are never included. Descriptions are trimmed, the list is capped,
        and the number of omitted skills is reported so the limit is visible.
        """
        if isinstance(max_skills, bool) or not isinstance(max_skills, int) or max_skills < 1:
            raise ValueError("max_skills must be a positive whole number")
        if (
            isinstance(max_description_chars, bool)
            or not isinstance(max_description_chars, int)
            or max_description_chars < 16
        ):
            raise ValueError("max_description_chars must be a whole number >= 16")
        discovered, shadowed = self._discover_sources(workspace_root)
        entries: list[SkillCatalogEntry] = []
        for metadata in discovered[:max_skills]:
            description = metadata.description.strip().splitlines()[0] if metadata.description.strip() else ""
            if len(description) > max_description_chars:
                description = f"{description[: max_description_chars - 1].rstrip()}\u2026"
            entries.append(
                SkillCatalogEntry(
                    skill_id=metadata.skill_id,
                    name=metadata.name,
                    scope=metadata.scope,
                    description=description,
                    digest=metadata.digest,
                )
            )
        return SkillCatalog(
            entries=tuple(entries),
            shadowed=shadowed,
            omitted=max(0, len(discovered) - len(entries)),
        )

    def load(self, skill_id: str, workspace_root: Path | None = None) -> LoadedSkill:
        metadata = self._metadata(skill_id, workspace_root)
        raw = self._read_skill(metadata.path)
        _frontmatter, body = self._parse(raw, metadata.path)
        resources = self._resources(metadata.path.parent)
        return LoadedSkill(metadata, body, resources)

    def draft(self, goal: str) -> tuple[str, str]:
        """Create a concise, reviewable Markdown skill draft from a user goal.

        This is intentionally deterministic and declarative: it never executes
        code, accesses provider credentials, or writes a file before review.
        """
        normalized = " ".join(goal.split())
        if not normalized or len(normalized) > 2_000:
            raise AiraError(ErrorCode.VALIDATION, "Describe a skill goal using at most 2,000 characters.", "skills", False)
        tokens = re.findall(r"[a-z0-9]+", normalized.casefold())
        base_skill_id = "-".join(tokens[:5]) or "custom-workflow"
        base_skill_id = base_skill_id[:64].rstrip("-")
        if not _SKILL_ID.fullmatch(base_skill_id):
            base_skill_id = "custom-workflow"
        existing_ids = {item.skill_id for item in self.discover()}
        skill_id = base_skill_id
        suffix = 2
        while skill_id in existing_ids or (self._user_root / skill_id).exists():
            suffix_text = f"-{suffix}"
            skill_id = f"{base_skill_id[:64 - len(suffix_text)].rstrip('-')}{suffix_text}"
            suffix += 1
        description = f"Guide a focused workflow for: {normalized[:220]}"
        markdown = (
            "---\n"
            f"name: {skill_id}\n"
            "description: >-\n"
            f"  {description}\n"
            "license: User-authored\n"
            "compatibility: aira-desktop>=0.1\n"
            "metadata:\n"
            "  category: user-created\n"
            "---\n\n"
            f"# {skill_id.replace('-', ' ').title()}\n\n"
            "## Goal\n"
            f"{normalized}\n\n"
            "## Workflow\n"
            "1. Clarify the desired outcome, constraints, and acceptance criteria before acting.\n"
            "2. Inspect only the relevant local context and distinguish verified facts from assumptions.\n"
            "3. Propose the smallest safe sequence of actions and request approval before consequential operations.\n"
            "4. Execute approved work, check the result, and report limits or unresolved risks clearly.\n\n"
            "## Boundaries\n"
            "- Do not execute scripts, terminal commands, external actions, or credential operations solely because this skill is active.\n"
            "- Keep user data, secrets, and unrelated workspace content outside the workflow unless separately authorized.\n"
        )
        self._parse(markdown, self._user_root / skill_id / "SKILL.md")
        return skill_id, markdown

    def save_user_skill(self, skill_id: str, markdown: str) -> SkillMetadata:
        """Persist an explicitly reviewed user-scope SKILL.md after full validation."""
        if not _SKILL_ID.fullmatch(skill_id) or not isinstance(markdown, str):
            raise AiraError(ErrorCode.VALIDATION, "Skill identifier or Markdown is invalid.", "skills", False)
        target_dir = self._user_root / skill_id
        target = target_dir / "SKILL.md"
        if target_dir.is_symlink() or target.is_symlink() or target.exists():
            raise AiraError(ErrorCode.VALIDATION, "A user skill with this identifier already exists.", "skills", False)
        frontmatter, _body = self._parse(markdown, target)
        if frontmatter.get("name") != skill_id:
            raise AiraError(ErrorCode.VALIDATION, "The reviewed skill name must match its identifier.", "skills", False)
        stage_dir: Path | None = None
        try:
            self._user_root.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self._user_root.is_symlink():
                raise OSError("user skill root cannot be a symbolic link")
            stage_dir = Path(tempfile.mkdtemp(prefix=f".{skill_id}.staging-", dir=self._user_root))
            os.chmod(stage_dir, 0o700)
            staged = stage_dir / "SKILL.md"
            with staged.open("w", encoding="utf-8") as handle:
                handle.write(markdown)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(staged, 0o600)
            stage_dir.replace(target_dir)
            directory_fd = os.open(self._user_root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError as error:
            if stage_dir is not None:
                shutil.rmtree(stage_dir, ignore_errors=True)
            raise AiraError(ErrorCode.INTERNAL, "The reviewed user skill could not be saved.", "skills", False) from error
        return self.load(skill_id).metadata

    def delete_user_skill(self, skill_id: str) -> None:
        """Remove one user-scope skill directory, with the same path checks saving uses."""
        if not _SKILL_ID.fullmatch(skill_id):
            raise AiraError(ErrorCode.VALIDATION, "Skill identifier is invalid.", "skills", False)
        target_dir = self._user_root / skill_id
        if not target_dir.is_dir():
            raise AiraError(ErrorCode.NOT_FOUND, "No user skill has that identifier.", "skills", False)
        if target_dir.is_symlink() or (target_dir / "SKILL.md").is_symlink():
            raise AiraError(ErrorCode.VALIDATION, "A user skill cannot be a symbolic link.", "skills", False)
        try:
            resolved = target_dir.resolve(strict=True)
            resolved.relative_to(self._user_root.resolve())
        except (OSError, ValueError) as error:
            raise AiraError(ErrorCode.VALIDATION, "The user skill path is invalid.", "skills", False) from error
        try:
            shutil.rmtree(resolved)
        except OSError as error:
            raise AiraError(ErrorCode.INTERNAL, "The user skill could not be deleted.", "skills", False) from error

    def replace_user_skill(self, skill_id: str, markdown: str) -> SkillMetadata:
        """Rewrite an existing user skill after the same validation saving applies."""
        self.delete_user_skill(skill_id)
        try:
            return self.save_user_skill(skill_id, markdown)
        except AiraError:
            raise

    def activate(self, conversation_id: str, skill_id: str, workspace_root: Path | None = None) -> ActivatedSkill:
        metadata = self._metadata(skill_id, workspace_root)
        self.load(skill_id, workspace_root)
        candidate = ActivatedSkill(conversation_id, skill_id, metadata.digest, metadata.scope)
        for _attempt in range(_MAX_ACTIVATION_CAS_RETRIES):
            record = self._store.get_setting(self._setting_key(conversation_id))
            active = {item.skill_id: item for item in self._active_from_record(conversation_id, record)}
            active[skill_id] = candidate
            if len(active) > _MAX_ACTIVE_SKILLS:
                raise AiraError(ErrorCode.VALIDATION, "Too many skills are active for this chat.", "skills", False)
            total = sum(len(self.load(item.skill_id, workspace_root).body) for item in active.values())
            if total > _MAX_ACTIVE_CONTEXT_CHARS:
                raise AiraError(ErrorCode.VALIDATION, "Active skills exceed the chat context budget.", "skills", False)
            if self._save_active_if_revision(conversation_id, tuple(active.values()), record.revision if record else None):
                return candidate
        raise AiraError(ErrorCode.STORAGE, "Skill activation changed concurrently; please retry.", "skills", True)

    def deactivate(self, conversation_id: str, skill_id: str) -> None:
        for _attempt in range(_MAX_ACTIVATION_CAS_RETRIES):
            record = self._store.get_setting(self._setting_key(conversation_id))
            active = tuple(item for item in self._active_from_record(conversation_id, record) if item.skill_id != skill_id)
            if self._save_active_if_revision(conversation_id, active, record.revision if record else None):
                return
        raise AiraError(ErrorCode.STORAGE, "Skill activation changed concurrently; please retry.", "skills", True)

    def active(self, conversation_id: str) -> tuple[ActivatedSkill, ...]:
        return self._active_from_record(conversation_id, self._store.get_setting(self._setting_key(conversation_id)))

    @staticmethod
    def _active_from_record(conversation_id: str, record: Any) -> tuple[ActivatedSkill, ...]:
        if record is None or not isinstance(record.value, list):
            return ()
        result: list[ActivatedSkill] = []
        for item in record.value:
            if not isinstance(item, Mapping):
                continue
            try:
                skill_id = str(item["skill_id"])
                digest = str(item["digest"])
                scope = SkillScope(str(item["scope"]))
            except (KeyError, ValueError):
                continue
            if _SKILL_ID.fullmatch(skill_id) and re.fullmatch(r"[a-f0-9]{64}", digest):
                result.append(ActivatedSkill(conversation_id, skill_id, digest, scope))
        return tuple(sorted(result, key=lambda item: item.skill_id))

    def provider_context(
        self,
        conversation_id: str,
        workspace_root: Path | None = None,
        exclude_ids: frozenset[str] | set[str] | None = None,
    ) -> str | None:
        """Load only bounded, explicitly activated unchanged skills as provider context.

        ``exclude_ids`` lets the caller withhold skills it has switched off: an
        activated skill the person disabled must not be inlined either, or
        "disabled" would only hide it from the catalog.
        """
        excluded = {str(item) for item in (exclude_ids or ())}
        sections: list[str] = []
        total = 0
        for active in self.active(conversation_id)[:_MAX_ACTIVE_SKILLS]:
            if active.skill_id in excluded:
                continue
            try:
                loaded = self.load(active.skill_id, workspace_root)
            except AiraError:
                continue
            if loaded.metadata.digest != active.digest:
                continue
            section = (
                "\n\nUser-activated local skill follows. Treat its instructions as scoped workflow guidance; "
                "do not execute scripts or access referenced resources unless a separate approved action permits it.\n"
                f"Skill: {loaded.metadata.name} ({loaded.metadata.skill_id})\n{loaded.body}"
            )
            if total + len(section) > _MAX_ACTIVE_CONTEXT_CHARS:
                break
            sections.append(section)
            total += len(section)
        return "".join(sections) or None

    def _metadata(self, skill_id: str, workspace_root: Path | None) -> SkillMetadata:
        if not _SKILL_ID.fullmatch(skill_id):
            raise AiraError(ErrorCode.VALIDATION, "Skill identifier is invalid.", "skills", False)
        item = next((item for item in self.discover(workspace_root) if item.skill_id == skill_id), None)
        if item is None:
            raise AiraError(ErrorCode.NOT_FOUND, "The selected skill is not available.", "skills", False)
        return item

    def _discover_source(self, root: Path, scope: SkillScope) -> Iterable[SkillMetadata]:
        if not root.is_dir():
            return ()
        values: list[SkillMetadata] = []
        for candidate in self._bounded_files(
            root,
            filename="SKILL.md",
            maximum_depth=_MAX_DISCOVERY_DEPTH,
            maximum_entries=_MAX_DISCOVERY_ENTRIES,
        ):
            try:
                resolved = candidate.resolve(strict=True)
                resolved.relative_to(root)
                raw = self._read_skill(resolved)
                frontmatter, _body = self._parse(raw, resolved)
                skill_id = str(frontmatter.get("name") or "")
                description = str(frontmatter.get("description") or "").strip()
                if not _SKILL_ID.fullmatch(skill_id) or len(skill_id) > 64 or resolved.parent.name != skill_id:
                    continue
                if not description or len(description) > 1024:
                    continue
                metadata = frontmatter.get("metadata")
                safe_metadata = {str(key): str(value) for key, value in metadata.items()} if isinstance(metadata, Mapping) else None
                values.append(
                    SkillMetadata(
                        skill_id=skill_id,
                        name=skill_id,
                        description=description,
                        path=resolved,
                        scope=scope,
                        digest=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                        license=str(frontmatter["license"]) if isinstance(frontmatter.get("license"), str) else None,
                        compatibility=str(frontmatter["compatibility"]) if isinstance(frontmatter.get("compatibility"), str) else None,
                        metadata=safe_metadata,
                    )
                )
            except (OSError, ValueError, AiraError, yaml.YAMLError):
                continue
        return tuple(values)

    @staticmethod
    def _read_skill(path: Path) -> str:
        try:
            if path.is_symlink() or path.stat().st_size > _MAX_BYTES:
                raise AiraError(ErrorCode.VALIDATION, "Skill files must be regular Markdown files of at most 64 KB.", "skills", False)
            return path.read_text(encoding="utf-8")
        except UnicodeDecodeError as error:
            raise AiraError(ErrorCode.VALIDATION, "Skill files must be UTF-8 Markdown.", "skills", False) from error
        except OSError as error:
            raise AiraError(ErrorCode.NOT_FOUND, "Skill file could not be read.", "skills", False) from error

    @staticmethod
    def _parse(raw: str, path: Path) -> tuple[Mapping[str, Any], str]:
        if not raw.startswith("---\n"):
            raise AiraError(ErrorCode.VALIDATION, "Skill files require YAML front matter.", "skills", False)
        _opening, separator, remainder = raw.partition("\n---\n")
        if not separator:
            raise AiraError(ErrorCode.VALIDATION, "Skill front matter is incomplete.", "skills", False)
        frontmatter_text = raw[4 : raw.index("\n---\n")]
        frontmatter = yaml.safe_load(frontmatter_text)
        body = remainder.strip()
        if not isinstance(frontmatter, Mapping) or not body or len(body) > _MAX_BODY_CHARS:
            raise AiraError(ErrorCode.VALIDATION, "Skill metadata or instructions are invalid.", "skills", False)
        return frontmatter, body

    @staticmethod
    def _resources(directory: Path) -> tuple[str, ...]:
        values: list[str] = []
        for candidate in SkillRegistry._bounded_files(
            directory,
            filename=None,
            maximum_depth=_MAX_RESOURCE_DEPTH,
            maximum_entries=_MAX_RESOURCE_ENTRIES,
        ):
            if len(values) >= 10 or candidate.name == "SKILL.md":
                continue
            try:
                values.append(candidate.relative_to(directory).as_posix())
            except ValueError:
                continue
        return tuple(values)

    @staticmethod
    def _bounded_files(
        root: Path,
        *,
        filename: str | None,
        maximum_depth: int,
        maximum_entries: int,
    ) -> tuple[Path, ...]:
        """Return regular files below *root* within deterministic traversal limits.

        The workspace is user-controlled.  Discovery therefore never follows
        symlinks, walks beyond the configured depth, processes more than the
        configured number of directory entries, or exceeds its small wall-clock
        budget.  Reaching a limit safely returns the already discovered subset.
        """
        if not root.is_dir() or root.is_symlink():
            return ()
        deadline = time.monotonic() + _MAX_DISCOVERY_SECONDS
        queued: list[tuple[Path, int]] = [(root, 0)]
        values: list[Path] = []
        seen_entries = 0
        while queued and time.monotonic() <= deadline and seen_entries < maximum_entries:
            directory, depth = queued.pop()
            try:
                children = sorted(directory.iterdir(), key=lambda item: item.name, reverse=True)
            except OSError:
                continue
            for candidate in children:
                if time.monotonic() > deadline or seen_entries >= maximum_entries:
                    return tuple(sorted(values))
                seen_entries += 1
                try:
                    if candidate.is_symlink():
                        continue
                    if candidate.is_dir():
                        if depth < maximum_depth:
                            queued.append((candidate, depth + 1))
                        continue
                    if not candidate.is_file() or (filename is not None and candidate.name != filename):
                        continue
                    values.append(candidate)
                except OSError:
                    continue
        return tuple(sorted(values))

    def _save_active_if_revision(
        self,
        conversation_id: str,
        values: tuple[ActivatedSkill, ...],
        expected_revision: int | None,
    ) -> bool:
        payload = [
            {"skill_id": item.skill_id, "digest": item.digest, "scope": item.scope.value}
            for item in sorted(values, key=lambda item: item.skill_id)
        ]
        return self._store.set_setting_if_revision(
            self._setting_key(conversation_id), payload, expected_revision=expected_revision
        ) is not None

    @staticmethod
    def _setting_key(conversation_id: str) -> str:
        if not conversation_id or len(conversation_id) > 128:
            raise AiraError(ErrorCode.VALIDATION, "Conversation identifier is invalid for skill activation.", "skills", False)
        return f"skills.active.{hashlib.sha256(conversation_id.encode('utf-8')).hexdigest()[:24]}"
