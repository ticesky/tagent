from tagent_agent_worker.dlp import inspect_egress


def test_阻止私钥出站() -> None:
    assert inspect_egress("-----BEGIN PRIVATE KEY-----\nsecret").rule_id == "PRIVATE_KEY"  # type: ignore[union-attr]


def test_普通文本可出站() -> None:
    assert inspect_egress("请总结这段普通文本") is None
