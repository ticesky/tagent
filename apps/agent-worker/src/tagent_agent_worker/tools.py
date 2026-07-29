from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import math
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

RiskLevel = Literal["low", "medium", "high"]
ToolStatus = Literal["requested", "started", "completed", "failed", "approval.required"]
ToolRunStatus = Literal["completed", "failed"]

_MAX_EXPRESSION_LENGTH = 120
_MAX_ABS_RESULT = 1_000_000_000_000

_DIRECTIVE_PATTERN = re.compile(
    r"\{\{\s*tool:calculator(?P<body>[^}]*)\}\}", re.IGNORECASE | re.DOTALL
)
_CALC_HINT_PATTERN = re.compile(
    r"(?:计算|算一下|calculator)[：:\s]*(?P<expr>[0-9+\-*/().%\s]{3,120})",
    re.IGNORECASE,
)
_SAFE_EXPRESSION_PATTERN = re.compile(r"^[0-9+\-*/().%\s]+$")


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
    arguments: dict[str, str]
    risk_level: RiskLevel = "low"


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
    directive = _DIRECTIVE_PATTERN.search(content)
    if directive is not None:
        body = directive.group("body").strip()
        if not body:
            raise ToolError("TOOL_ARGUMENT_INVALID", "工具指令缺少表达式")
        if body.startswith("expression="):
            _, _, raw = body.partition("=")
            raw = raw.strip().strip('"').strip("'")
        else:
            raw = body
        return _clean_expression(raw)

    hint = _CALC_HINT_PATTERN.search(content)
    if hint is not None:
        return _clean_expression(hint.group("expr"))
    return None


def detect_tool_call(run_id: str, content: str) -> ToolCall | None:
    """从首轮受控提示词中提取工具调用。

    这里先保留最小、可审计的内置协议：用户显式写出 calculator 指令时才触发。
    这样工具执行边界清晰，后续接入 LangChain 原生 tool calling 时也能直接复用
    同一套事件、取消和审计逻辑。
    """

    expression = _extract_directive_expression(content)
    if expression is None:
        return None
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
) -> ToolResult:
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
