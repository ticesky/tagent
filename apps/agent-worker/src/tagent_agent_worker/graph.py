from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from .dlp import inspect_egress


class RuntimeState(TypedDict):
    messages: list[dict[str, str]]
    dlp_rule: str | None
    dlp_hash: str | None


def load_context(state: RuntimeState) -> RuntimeState:
    return state


def egress_guard(state: RuntimeState) -> RuntimeState:
    combined = "\n".join(message["content"] for message in state["messages"])
    violation = inspect_egress(combined)
    return {
        **state,
        "dlp_rule": violation.rule_id if violation else None,
        "dlp_hash": violation.content_hash if violation else None,
    }


def call_model(state: RuntimeState) -> RuntimeState:
    """显式标记模型调用边界；实际流由 Worker 驱动，便于取消与草稿落库。"""
    return state


def persist_answer(state: RuntimeState) -> RuntimeState:
    """显式标记答案持久化边界，后续工具循环可以在此扩展。"""
    return state


def build_runtime_graph():  # type: ignore[no-untyped-def]
    """首轮图只负责确定性预处理；流式模型节点由Worker驱动并写入事件。

    这样既保留LangGraph状态边界，也避免在图节点内部隐藏数据库副作用；后续工具节点
    将继续沿用这个原则，在每个外部副作用前后显式保存Checkpoint。
    """
    graph = StateGraph(RuntimeState)
    graph.add_node("load_context", load_context)
    graph.add_node("egress_guard", egress_guard)
    graph.add_node("call_model", call_model)
    graph.add_node("persist_answer", persist_answer)
    graph.add_edge(START, "load_context")
    graph.add_edge("load_context", "egress_guard")
    graph.add_edge("egress_guard", "call_model")
    graph.add_edge("call_model", "persist_answer")
    graph.add_edge("persist_answer", END)
    return graph.compile()
