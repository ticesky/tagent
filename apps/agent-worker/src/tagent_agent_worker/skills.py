from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tagent_agent_api.models import SkillPackage

SkillScope = Literal["system", "org", "user"]

_SKILL_DIRECTIVE_PATTERN = re.compile(r"\{\{\s*skill:(?P<key>[A-Za-z0-9_.-]{1,100})\s*\}\}")


@dataclass(frozen=True)
class SkillDefinition:
    skill_key: str
    scope: SkillScope
    owner_id: str | None
    name: str
    description: str
    version: str
    trigger_keywords: list[str]
    always_on: bool
    content: str
    content_sha256: str


@dataclass(frozen=True)
class SkillMatch:
    skill: SkillDefinition
    reason: Literal["explicit", "always_on", "keyword"]


def explicit_skill_keys(content: str) -> set[str]:
    return {match.group("key") for match in _SKILL_DIRECTIVE_PATTERN.finditer(content)}


async def load_skills(
    session: AsyncSession,
    *,
    root_dir: str,
    org_id: str,
    user_id: str,
    max_content_chars: int,
) -> list[SkillDefinition]:
    """同时加载 MySQL 与文件型 Skill。

    MySQL 是后续上传管理的权威存储；文件目录保留给系统内置和本机开发。两边
    如果出现相同 ``scope + key``，MySQL 优先，避免热修文件意外覆盖已发布版本。
    """

    skills: dict[tuple[SkillScope, str], SkillDefinition] = {}
    for item in _load_file_skills(root_dir, org_id, user_id, max_content_chars):
        skills[(item.scope, item.skill_key)] = item
    for item in await _load_database_skills(session, org_id, user_id, max_content_chars):
        skills[(item.scope, item.skill_key)] = item
    return _dedupe_by_scope(skills.values())


def select_matching_skills(
    skills: Sequence[SkillDefinition],
    content: str,
    *,
    max_matches: int,
) -> list[SkillMatch]:
    explicit = explicit_skill_keys(content)
    normalized = content.lower()
    matches: list[SkillMatch] = []
    for skill in skills:
        if skill.skill_key in explicit:
            matches.append(SkillMatch(skill, "explicit"))
            continue
        if skill.always_on:
            matches.append(SkillMatch(skill, "always_on"))
            continue
        haystacks = [skill.skill_key, skill.name, skill.description, *skill.trigger_keywords]
        if any(value and value.lower() in normalized for value in haystacks):
            matches.append(SkillMatch(skill, "keyword"))
    return sorted(matches, key=_skill_match_sort_key)[:max_matches]


def build_skill_context(matches: Sequence[SkillMatch]) -> dict[str, str] | None:
    if not matches:
        return None
    blocks: list[str] = [
        "下面是已匹配的 Skill 指令。请优先遵守这些约束；若与系统安全策略冲突，以系统安全策略为准。"
    ]
    for match in matches:
        skill = match.skill
        blocks.extend(
            [
                "",
                f"[Skill:{skill.scope}/{skill.skill_key}@{skill.version}; reason={match.reason}]",
                skill.content,
            ]
        )
    return {"role": "system", "content": "\n".join(blocks)}


async def _load_database_skills(
    session: AsyncSession, org_id: str, user_id: str, max_content_chars: int
) -> list[SkillDefinition]:
    rows = list(
        await session.scalars(
            select(SkillPackage)
            .where(
                SkillPackage.status == "active",
                (
                    (SkillPackage.scope == "system")
                    | ((SkillPackage.scope == "org") & (SkillPackage.org_id == org_id))
                    | ((SkillPackage.scope == "user") & (SkillPackage.user_id == user_id))
                ),
            )
            .order_by(SkillPackage.updated_at.desc())
        )
    )
    result: list[SkillDefinition] = []
    for row in rows:
        scope = _scope(row.scope)
        if scope is None:
            continue
        content = row.content_blob.decode("utf-8", errors="replace")[:max_content_chars]
        result.append(
            SkillDefinition(
                skill_key=row.skill_key,
                scope=scope,
                owner_id=row.user_id if scope == "user" else row.org_id,
                name=row.name,
                description=row.description,
                version=row.version,
                trigger_keywords=[str(item) for item in row.trigger_keywords or []],
                always_on=row.always_on,
                content=content,
                content_sha256=row.content_sha256,
            )
        )
    return result


def _load_file_skills(
    root_dir: str, org_id: str, user_id: str, max_content_chars: int
) -> list[SkillDefinition]:
    root = Path(root_dir)
    if not root.exists():
        return []
    candidates = [
        ("system", None, root / "system"),
        ("org", org_id, root / "org" / org_id),
        ("user", user_id, root / "user" / user_id),
    ]
    result: list[SkillDefinition] = []
    for raw_scope, owner_id, directory in candidates:
        if not directory.exists():
            continue
        for skill_file in sorted(directory.glob("*/SKILL.md")):
            scope = _scope(raw_scope)
            if scope is None:
                continue
            result.append(_parse_file_skill(skill_file, scope, owner_id, max_content_chars))
    return result


def _parse_file_skill(
    path: Path, scope: SkillScope, owner_id: str | None, max_content_chars: int
) -> SkillDefinition:
    raw = path.read_text("utf-8")[:max_content_chars]
    metadata, content = _split_front_matter(raw)
    skill_key = str(metadata.get("skill_key") or path.parent.name)
    name = str(metadata.get("name") or skill_key)
    description = str(metadata.get("description") or "")
    version = str(metadata.get("version") or "file")
    triggers = _metadata_list(metadata.get("trigger_keywords") or metadata.get("triggers"))
    always_on = str(metadata.get("always_on") or "false").lower() == "true"
    return SkillDefinition(
        skill_key=skill_key,
        scope=scope,
        owner_id=owner_id,
        name=name,
        description=description,
        version=version,
        trigger_keywords=triggers,
        always_on=always_on,
        content=content.strip(),
        content_sha256=hashlib.sha256(content.encode()).hexdigest(),
    )


def _split_front_matter(raw: str) -> tuple[dict[str, str], str]:
    if not raw.startswith("---"):
        return {}, raw
    _, _, remainder = raw.partition("\n")
    metadata_text, separator, content = remainder.partition("\n---")
    if not separator:
        return {}, raw
    metadata: dict[str, str] = {}
    for line in metadata_text.splitlines():
        key, separator, value = line.partition(":")
        if separator:
            metadata[key.strip()] = value.strip().strip('"').strip("'")
    return metadata, content.lstrip("\n")


def _metadata_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return []


def _dedupe_by_scope(skills: Iterable[SkillDefinition]) -> list[SkillDefinition]:
    """同名 Skill 按 user > org > system 覆盖。

    这样用户私有 Skill 可以覆盖组织默认行为，组织 Skill 可以覆盖系统内置模板，
    但不同 key 的 Skill 仍可同时生效。
    """

    priority = {"system": 0, "org": 1, "user": 2}
    selected: dict[str, SkillDefinition] = {}
    for skill in sorted(skills, key=lambda item: priority[item.scope]):
        selected[skill.skill_key] = skill
    return list(selected.values())


def _skill_match_sort_key(match: SkillMatch) -> tuple[int, int, str]:
    reason_priority = {"explicit": 0, "always_on": 1, "keyword": 2}
    scope_priority = {"user": 0, "org": 1, "system": 2}
    return (
        reason_priority[match.reason],
        scope_priority[match.skill.scope],
        match.skill.skill_key,
    )


def _scope(value: str) -> SkillScope | None:
    if value in {"system", "org", "user"}:
        return value  # type: ignore[return-value]
    return None

