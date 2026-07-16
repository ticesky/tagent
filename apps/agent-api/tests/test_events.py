from datetime import UTC, datetime

from tagent_agent_api.main import snapshot_events
from tagent_agent_api.models import Message, Run


def test_快照覆盖携带权威序号与草稿() -> None:
    now = datetime.now(UTC)
    run = Run(
        id="run-1",
        thread_id="thread-1",
        user_id="user-1",
        input_message_id="input-1",
        output_message_id="output-1",
        idempotency_key="key",
        request_hash="hash",
        status="running",
        last_seq=12,
        created_at=now,
    )
    message = Message(
        id="output-1",
        thread_id="thread-1",
        run_id="run-1",
        role="assistant",
        content="权威草稿",
        status="streaming",
        sequence=2,
    )

    run_snapshot, message_snapshot = snapshot_events(run, message)

    assert run_snapshot["payload"]["last_seq"] == 12
    assert message_snapshot["payload"]["content"] == "权威草稿"
    assert run_snapshot["seq"] == message_snapshot["seq"] == 12
