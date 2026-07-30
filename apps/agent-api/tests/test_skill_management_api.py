from conftest import auth_header
from httpx import AsyncClient


async def test_普通用户只能创建和管理自己的user_skill(client: AsyncClient) -> None:
    forbidden = await client.post(
        "/api/v1/skills",
        json={
            "scope": "org",
            "skill_key": "writer",
            "name": "组织写作",
            "content": "组织规则",
        },
        headers=auth_header(),
    )
    assert forbidden.status_code == 403

    created = await client.post(
        "/api/v1/skills",
        json={
            "scope": "user",
            "skill_key": "writer",
            "name": "个人写作",
            "content": "个人规则",
        },
        headers=auth_header(),
    )
    assert created.status_code == 201
    skill_id = created.json()["id"]

    disabled = await client.post(f"/api/v1/skills/{skill_id}/disable", headers=auth_header())
    assert disabled.status_code == 200
    assert disabled.json()["status"] == "disabled"


async def test_admin可创建org_skill且校验dlp(client: AsyncClient) -> None:
    created = await client.post(
        "/api/v1/skills",
        json={
            "scope": "org",
            "skill_key": "reviewer",
            "name": "组织评审",
            "content": "请关注并发和安全",
            "trigger_keywords": ["评审"],
        },
        headers=auth_header("admin-1", "admin"),
    )
    assert created.status_code == 201
    validation = await client.post(
        f"/api/v1/skills/{created.json()['id']}/validate",
        headers=auth_header("admin-1", "admin"),
    )
    assert validation.json()["ok"] is True

    blocked = await client.post(
        "/api/v1/skills",
        json={
            "scope": "org",
            "skill_key": "leaky",
            "name": "泄露",
            "content": "mysql://root:password@db/prod",
        },
        headers=auth_header("admin-1", "admin"),
    )
    assert blocked.status_code == 400
    assert blocked.json()["detail"]["code"] == "SKILL_INVALID"
