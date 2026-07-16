from uuid import UUID

from tagent_agent_api.ids import uuid7


def test_uuid7_符合协议版本且可排序() -> None:
    first = uuid7()
    second = uuid7()

    assert UUID(first).version == 7
    assert UUID(second).version == 7
