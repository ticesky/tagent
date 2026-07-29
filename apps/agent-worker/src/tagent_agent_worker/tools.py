from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import math
import re
import shlex
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

RiskLevel = Literal["low", "medium", "high"]
ToolSource = Literal["builtin", "mcp"]
ToolStatus = Literal["requested", "started", "completed", "failed", "approval.required"]
ToolRunStatus = Literal["completed", "failed"]

_MAX_EXPRESSION_LENGTH = 120
_MAX_ABS_RESULT = 1_000_000_000_000

_CALC_HINT_PATTERN = re.compile(
    r"(?:计算|算一下|calculator)[：:\s]*(?P<expr>[0-9+\-*/().%\s]{3,120})",
    re.IGNORECASE,
)
_SAFE_EXPRESSION_PATTERN = re.compile(r"^[0-9+\-*/().%\s]+$")
_FIELD_PATTERN_TEMPLATE = r"\b{name}\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s]+)"


class ToolError(RuntimeError):
    """工具执行失败时携带稳定错误码，调用方只能暴露安全消息。"""

    def __init__(self, error_code: str, safe_message: str) -> None:
        super().__init__(f"{error_code}:{safe_message}")
        self.error_code = error_code
        self.safe_message = safe_message


@dataclass(frozen=True)
class ToolCall:
    tool_call_id: str
    name: str
    arguments: dict[str, Any]
    risk_level: RiskLevel = "low"
    source: ToolSource = "builtin"
    server_name: str | None = None
    remote_name: str | None = None


@dataclass(frozen=True)
class ToolResult:
    tool_call_id: str
    name: str
    status: ToolRunStatus
    content: str
    error_code: str | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    risk_level: RiskLevel
    run: Callable[[Mapping[str, Any]], Awaitable[str]]


def _stable_tool_call_id(run_id: str, name: str, arguments: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        {"run_id": run_id, "name": name, "arguments": arguments},
        sort_keys=True,
        ensure_ascii=False,
    ).encode()
    return f"tool_{hashlib.sha256(encoded).hexdigest()[:16]}"


def _iter_directives(content: str) -> list[str]:
    """提取 ``{{...}}`` 指令。

    这里不用正则一次性吞 JSON 参数，因为 MCP 参数本身会包含 ``{}``；用明确
    的双大括号边界能避免 JSON 内部右括号提前截断。
    """

    directives: list[str] = []
    index = 0
    while True:
        start = content.find("{{", index)
        if start < 0:
            break
        position = start + 2
        nesting = 0
        quote: str | None = None
        escape = False
        while position < len(content):
            char = content[position]
            if quote:
                if escape:
                    escape = False
                elif char == "\\":
                    escape = True
                elif char == quote:
                    quote = None
                position += 1
                continue
            if char in {"'", '"'}:
                quote = char
                position += 1
                continue
            if char == "{":
                nesting += 1
                position += 1
                continue
            if char == "}":
                if nesting > 0:
                    nesting -= 1
                    position += 1
                    continue
                if position + 1 < len(content) and content[position + 1] == "}":
                    directives.append(content[start + 2 : position].strip())
                    index = position + 2
                    break
            position += 1
        else:
            break
    return directives


def _unquote(value: str) -> str:
    value = value.strip()
    if (value.startswith('"') and value.endswith('"')) or (
        value.startswith("'") and value.endswith("'")
    ):
        try:
            parsed = shlex.split(value)
        except ValueError:
            return value[1:-1]
        return parsed[0] if parsed else ""
    return value


def _field(body: str, name: str) -> str | None:
    pattern = re.compile(_FIELD_PATTERN_TEMPLATE.format(name=re.escape(name)))
    match = pattern.search(body)
    return _unquote(match.group(1)) if match else None


def _parse_json_object(raw: str) -> dict[str, Any]:
    raw = raw.strip()
    if not raw:
        return {}
    if raw[0] in {"'", '"'}:
        try:
            raw = shlex.split(raw)[0]
        except (IndexError, ValueError) as exc:
            raise ToolError("TOOL_ARGUMENT_INVALID", "MCP arguments 不是合法 JSON") from exc
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ToolError("TOOL_ARGUMENT_INVALID", "MCP arguments 不是合法 JSON") from exc
    if not isinstance(value, dict):
        raise ToolError("TOOL_ARGUMENT_INVALID", "MCP arguments 必须是 JSON 对象")
    return dict(value)


def _extract_arguments_json(body: str) -> dict[str, Any]:
    match = re.search(r"\barguments\s*=\s*", body)
    if not match:
        return {}
    return _parse_json_object(body[match.end() :])


def _clean_expression(value: str) -> str:
    expression = value.strip().rstrip("。；，,.;")
    if len(expression) > _MAX_EXPRESSION_LENGTH:
        raise ToolError("TOOL_ARGUMENT_INVALID", "表达式过长")
    if not _SAFE_EXPRESSION_PATTERN.fullmatch(expression):
        raise ToolError("TOOL_ARGUMENT_INVALID", "表达式包含不支持的字符")
    if not any(token in expression for token in ("+", "-", "*", "/", "%")):
        raise ToolError("TOOL_ARGUMENT_INVALID", "表达式缺少运算符")
    return expression


def _extract_directive_expression(content: str) -> str | None:
    for directive in _iter_directives(content):
        lower = directive.lower()
        if not lower.startswith("tool:calculator"):
            continue
        body = directive[len("tool:calculator") :].strip()
        if not body:
            raise ToolError("TOOL_ARGUMENT_INVALID", "工具指令缺少表达式")
        expression = _field(body, "expression")
        raw = expression if expression is not None else body
        return _clean_expression(raw)

    hint = _CALC_HINT_PATTERN.search(content)
    if hint is not None:
        return _clean_expression(hint.group("expr"))
    return None


def _extract_mcp_call(
    content: str, mcp_risk_levels: Mapping[str, RiskLevel] | None
) -> tuple[str, str, dict[str, Any], RiskLevel] | None:
    for directive in _iter_directives(content):
        lower = directive.lower()
        if lower.startswith("mcp:"):
            target_and_args = directive[len("mcp:") :].strip()
            target, _, raw_arguments = target_and_args.partition(" ")
            server_name, separator, tool_name = target.partition(".")
            if not separator or not server_name or not tool_name:
                raise ToolError("TOOL_ARGUMENT_INVALID", "MCP 指令必须写成 server.tool")
            arguments = _parse_json_object(raw_arguments or "{}")
            risk = (mcp_risk_levels or {}).get(server_name, "medium")
            return server_name, tool_name, arguments, risk

        if lower.startswith("tool:mcp") or lower.startswith("mcp "):
            body = (
                directive[len("tool:mcp") :].strip()
                if lower.startswith("tool:mcp")
                else directive[len("mcp") :].strip()
            )
            field_server_name = _field(body, "server")
            field_tool_name = _field(body, "name")
            if not field_server_name or not field_tool_name:
                raise ToolError("TOOL_ARGUMENT_INVALID", "MCP 指令缺少 server 或 name")
            arguments = _extract_arguments_json(body)
            risk = (mcp_risk_levels or {}).get(field_server_name, "medium")
            return field_server_name, field_tool_name, arguments, risk
    return None


def detect_tool_call(
    run_id: str,
    content: str,
    mcp_risk_levels: Mapping[str, RiskLevel] | None = None,
) -> ToolCall | None:
    """从首轮受控提示词中提取工具调用。

    这里先保留最小、可审计的内置协议：用户显式写出 calculator 指令时才触发。
    这样工具执行边界清晰，后续接入 LangChain 原生 tool calling 时也能直接复用
    同一套事件、取消和审计逻辑。
    """

    expression = _extract_directive_expression(content)
    if expression is None:
        mcp_call = _extract_mcp_call(content, mcp_risk_levels)
        if mcp_call is None:
            return None
        server_name, tool_name, arguments, risk_level = mcp_call
        display_name = f"mcp.{server_name}.{tool_name}"
        return ToolCall(
            tool_call_id=_stable_tool_call_id(run_id, display_name, arguments),
            name=display_name,
            arguments=arguments,
            risk_level=risk_level,
            source="mcp",
            server_name=server_name,
            remote_name=tool_name,
        )
    arguments = {"expression": expression}
    return ToolCall(
        tool_call_id=_stable_tool_call_id(run_id, "calculator", arguments),
        name="calculator",
        arguments=arguments,
        risk_level="low",
    )


def _evaluate_ast(node: ast.AST) -> int | float:
    if isinstance(node, ast.Expression):
        return _evaluate_ast(node.body)
    if isinstance(node, ast.Constant):
        value = node.value
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ToolError("TOOL_ARGUMENT_INVALID", "表达式只能包含数字")
        if isinstance(value, float) and not math.isfinite(value):
            raise ToolError("TOOL_ARGUMENT_INVALID", "表达式包含无穷或非数值")
        if abs(float(value)) > _MAX_ABS_RESULT:
            raise ToolError("TOOL_ARGUMENT_INVALID", "数值超出允许范围")
        return value
    if isinstance(node, ast.UnaryOp):
        operand = _evaluate_ast(node.operand)
        if isinstance(node.op, ast.UAdd):
            return operand
        if isinstance(node.op, ast.USub):
            return -operand
        raise ToolError("TOOL_ARGUMENT_INVALID", "不支持的单目运算")
    if isinstance(node, ast.BinOp):
        left = _evaluate_ast(node.left)
        right = _evaluate_ast(node.right)
        if isinstance(node.op, ast.Add):
            result = left + right
        elif isinstance(node.op, ast.Sub):
            result = left - right
        elif isinstance(node.op, ast.Mult):
            result = left * right
        elif isinstance(node.op, ast.Div):
            if right == 0:
                raise ToolError("TOOL_ARGUMENT_INVALID", "除数不能为0")
            result = left / right
        elif isinstance(node.op, ast.FloorDiv):
            if right == 0:
                raise ToolError("TOOL_ARGUMENT_INVALID", "除数不能为0")
            result = left // right
        elif isinstance(node.op, ast.Mod):
            if right == 0:
                raise ToolError("TOOL_ARGUMENT_INVALID", "除数不能为0")
            result = left % right
        elif isinstance(node.op, ast.Pow):
            if abs(right) > 12:
                raise ToolError("TOOL_ARGUMENT_INVALID", "幂运算指数过大")
            result = left**right
        else:
            raise ToolError("TOOL_ARGUMENT_INVALID", "不支持的运算符")
        if isinstance(result, float) and not math.isfinite(result):
            raise ToolError("TOOL_ARGUMENT_INVALID", "运算结果无效")
        if abs(float(result)) > _MAX_ABS_RESULT:
            raise ToolError("TOOL_ARGUMENT_INVALID", "运算结果超出允许范围")
        return result
    raise ToolError("TOOL_ARGUMENT_INVALID", "表达式结构不被支持")


def calculate_expression(expression: str) -> str:
    normalized = _clean_expression(expression)
    try:
        parsed = ast.parse(normalized, mode="eval")
    except SyntaxError as exc:
        raise ToolError("TOOL_ARGUMENT_INVALID", "表达式解析失败") from exc
    value = _evaluate_ast(parsed)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, float):
        return f"{value:.12g}"
    return str(value)


async def _run_calculator(arguments: Mapping[str, Any]) -> str:
    expression = str(arguments.get("expression") or "")
    return calculate_expression(expression)


TOOL_REGISTRY: dict[str, ToolSpec] = {
    "calculator": ToolSpec(
        name="calculator",
        description="执行安全的四则运算和幂运算。",
        risk_level="low",
        run=_run_calculator,
    )
}


async def run_tool(
    tool_call: ToolCall,
    *,
    timeout_seconds: float,
    mcp_servers_json: str | None = None,
) -> ToolResult:
    if tool_call.source == "mcp":
        if not tool_call.server_name or not tool_call.remote_name:
            raise ToolError("MCP_TOOL_INVALID", "MCP 工具调用缺少 server 或 name")
        try:
            from .mcp import McpClientError, call_mcp_tool

            content = await asyncio.wait_for(
                call_mcp_tool(
                    mcp_servers_json,
                    tool_call.server_name,
                    tool_call.remote_name,
                    tool_call.arguments,
                ),
                timeout_seconds,
            )
        except TimeoutError as exc:
            raise ToolError("MCP_TIMEOUT", "MCP 工具执行超时") from exc
        except McpClientError as exc:
            raise ToolError(exc.error_code, exc.safe_message) from exc
        return ToolResult(
            tool_call_id=tool_call.tool_call_id,
            name=tool_call.name,
            status="completed",
            content=content,
        )

    spec = TOOL_REGISTRY.get(tool_call.name)
    if spec is None:
        raise ToolError("TOOL_NOT_FOUND", f"未找到工具：{tool_call.name}")
    try:
        content = await asyncio.wait_for(spec.run(tool_call.arguments), timeout_seconds)
    except TimeoutError as exc:
        raise ToolError("TOOL_TIMEOUT", "工具执行超时") from exc
    except ToolError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ToolError("TOOL_FAILED", "工具执行失败") from exc
    return ToolResult(
        tool_call_id=tool_call.tool_call_id,
        name=tool_call.name,
        status="completed",
        content=content,
    )


def build_tool_result_context(
    original_content: str, tool_call: ToolCall, result: ToolResult
) -> dict[str, str]:
    """把工具结果压回模型上下文。

    这里不回放工具原始参数给模型，避免未来扩展到高敏感工具时把不必要的原文再次
    扩散到后续提示词里；只传原始问题和已审计的结果。
    """

    return {
        "role": "user",
        "content": "\n".join(
            [
                "请基于下面的工具结果回答用户，不要再次计算。",
                f"原始问题：{original_content}",
                f"工具名称：{tool_call.name}",
                f"工具结果：{result.content}",
            ]
        ),
    }


def preview_tool_arguments(arguments: Mapping[str, Any]) -> str:
    preview = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
    return preview if len(preview) <= 180 else f"{preview[:177]}..."
