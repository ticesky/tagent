from pathlib import Path
from types import SimpleNamespace

from tagent_agent_worker.skills import build_skill_context, load_skills, select_matching_skills


class _EmptySession:
    async def scalars(self, *_: object, **__: object) -> list[object]:
        return []


class _SkillSession:
    def __init__(self, rows: list[SimpleNamespace]) -> None:
        self.rows = rows

    async def scalars(self, *_: object, **__: object) -> list[SimpleNamespace]:
        return self.rows


def _write_skill(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


async def test_加载_system_org_user_三类文件skill并按用户覆盖(tmp_path: Path) -> None:
    _write_skill(
        tmp_path / "system" / "writer" / "SKILL.md",
        "---\nname: 系统写作\ntrigger_keywords: 写作\n---\n系统写作规则",
    )
    _write_skill(
        tmp_path / "org" / "default" / "writer" / "SKILL.md",
        "---\nname: 组织写作\ntrigger_keywords: 写作\n---\n组织写作规则",
    )
    _write_skill(
        tmp_path / "user" / "user-1" / "writer" / "SKILL.md",
        "---\nname: 个人写作\ntrigger_keywords: 写作\n---\n个人写作规则",
    )

    skills = await load_skills(
        _EmptySession(),  # type: ignore[arg-type]
        root_dir=str(tmp_path),
        org_id="default",
        user_id="user-1",
        max_content_chars=1000,
    )
    matches = select_matching_skills(skills, "帮我写作一段介绍", max_matches=5)
    context = build_skill_context(matches)

    assert [skill.skill_key for skill in skills] == ["writer"]
    assert matches[0].skill.scope == "user"
    assert context is not None
    assert "个人写作规则" in context["content"]


async def test_显式skill指令优先匹配(tmp_path: Path) -> None:
    _write_skill(
        tmp_path / "system" / "reviewer" / "SKILL.md",
        "---\nname: 代码评审\ntrigger_keywords: review\n---\n请关注并发和安全问题",
    )

    skills = await load_skills(
        _EmptySession(),  # type: ignore[arg-type]
        root_dir=str(tmp_path),
        org_id="default",
        user_id="user-1",
        max_content_chars=1000,
    )
    matches = select_matching_skills(skills, "{{skill:reviewer}} 帮我看看", max_matches=5)

    assert matches[0].reason == "explicit"
    assert matches[0].skill.name == "代码评审"


async def test_数据库skill覆盖文件skill并支持三类作用域(tmp_path: Path) -> None:
    _write_skill(
        tmp_path / "system" / "writer" / "SKILL.md",
        "---\nname: 文件写作\ntrigger_keywords: 写作\n---\n文件规则",
    )
    session = _SkillSession(
        [
            SimpleNamespace(
                scope="system",
                org_id=None,
                user_id=None,
                skill_key="writer",
                name="数据库系统写作",
                description="",
                version="2.0.0",
                trigger_keywords=["写作"],
                always_on=False,
                content_blob="数据库系统规则".encode(),
                content_sha256="system-hash",
            ),
            SimpleNamespace(
                scope="org",
                org_id="default",
                user_id=None,
                skill_key="reviewer",
                name="组织评审",
                description="",
                version="1.0.0",
                trigger_keywords=["评审"],
                always_on=False,
                content_blob="组织评审规则".encode(),
                content_sha256="org-hash",
            ),
            SimpleNamespace(
                scope="user",
                org_id=None,
                user_id="user-1",
                skill_key="tone",
                name="个人语气",
                description="",
                version="1.0.0",
                trigger_keywords=["语气"],
                always_on=False,
                content_blob="个人语气规则".encode(),
                content_sha256="user-hash",
            ),
        ]
    )

    skills = await load_skills(
        session,  # type: ignore[arg-type]
        root_dir=str(tmp_path),
        org_id="default",
        user_id="user-1",
        max_content_chars=1000,
    )

    by_key = {skill.skill_key: skill for skill in skills}
    assert by_key["writer"].name == "数据库系统写作"
    assert by_key["writer"].content == "数据库系统规则"
    assert by_key["reviewer"].scope == "org"
    assert by_key["tone"].scope == "user"
