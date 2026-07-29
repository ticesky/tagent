import pytest

from tagent_agent_worker.tools import (
    ToolCall,
    ToolError,
    ToolResult,
    build_tool_result_context,
    calculate_expression,
    detect_tool_call,
    run_tool,
)


def test_显式计算提示会生成稳定工具调用() -> None:
    call = detect_tool_call("run-1", "请计算 1+2*3")

    assert call is not None
    assert call.name == "calculator"
    assert call.risk_level == "low"
    assert call.arguments == {"expression": "1+2*3"}
    other = detect_tool_call("run-1", "请计算 1+2*3")
    assert other is not None
    assert call.tool_call_id == other.tool_call_id


def test_mcp指令会生成远程工具调用() -> None:
    call = detect_tool_call(
        "run-1",
        '{{mcp:math.add {"a": 1, "b": 2}}}',
        {"math": "low"},
    )

    assert call is not None
    assert call.source == "mcp"
    assert call.name == "mcp.math.add"
    assert call.server_name == "math"
    assert call.remote_name == "add"
    assert call.arguments == {"a": 1, "b": 2}
    assert call.risk_level == "low"


def test_计算器只允许安全表达式() -> None:
    assert calculate_expression("(1+2)*3") == "9"
    with pytest.raises(ToolError) as error:
        calculate_expression("__import__('os').system('whoami')")
    assert error.value.error_code == "TOOL_ARGUMENT_INVALID"


@pytest.mark.asyncio
async def test_运行内置计算器工具() -> None:
    result = await run_tool(
        ToolCall(
            tool_call_id="tool-1",
            name="calculator",
            arguments={"expression": "10/4"},
            risk_level="low",
        ),
        timeout_seconds=1,
    )

    assert result.status == "completed"
    assert result.content == "2.5"


@pytest.mark.asyncio
async def test_未知工具返回稳定错误码() -> None:
    with pytest.raises(ToolError) as error:
        await run_tool(
            ToolCall(
                tool_call_id="tool-1",
                name="missing",
                arguments={},
                risk_level="low",
            ),
            timeout_seconds=1,
        )
    assert error.value.error_code == "TOOL_NOT_FOUND"


def test_工具结果上下文只传递审计后的结果() -> None:
    call = ToolCall(
        tool_call_id="tool-1",
        name="calculator",
        arguments={"expression": "1+2"},
        risk_level="low",
    )
    context = build_tool_result_context(
        "请计算 1+2",
        call,
        result=ToolResult(
            tool_call_id="tool-1",
            name="calculator",
            status="completed",
            content="3",
        ),
    )

    assert context["role"] == "user"
    assert "工具结果：3" in context["content"]
