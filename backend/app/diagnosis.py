import asyncio
import logging
import os
from typing import TypedDict

from fastmcp import Client
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph

logger = logging.getLogger(__name__)
SAMPLE_TOOL = "get_sample_pod_event"


class Turn(TypedDict):
    message: str
    report: str
    tool_steps: list[dict]
    error: str | None


class Diagnosis(TypedDict, total=False):
    message: str
    run_id: str
    evidence: dict[str, str]
    turns: list[Turn]


async def read_sample_event() -> dict[str, str]:
    async with asyncio.timeout(5):
        async with Client(os.environ["MCP_URL"], timeout=3, init_timeout=3) as client:
            result = await client.call_tool(SAMPLE_TOOL)
    event = result.data
    if not isinstance(event, dict) or any(
        not isinstance(event.get(key), str) for key in ("namespace", "pod", "reason")
    ):
        raise ValueError("Invalid MCP sample pod event")
    return event


async def diagnose(state: Diagnosis) -> Diagnosis:
    write = get_stream_writer()
    evidence = state.get("evidence")
    reused = evidence is not None
    steps = []
    error = None
    if evidence is None:
        step = {"call_id": state["run_id"], "tool": SAMPLE_TOOL, "args": {}}
        write(("tool_start", step))
        try:
            evidence = await read_sample_event()
            step = {**step, "status": "success", "summary": evidence["reason"]}
        except Exception:
            logger.warning("MCP sample query failed", exc_info=True)
            error = "无法获取 Pod 事件，请检查 MCP 服务后重试。"
            step = {**step, "status": "error", "summary": error}
        steps.append(step)
        write(("tool_end", step))
        if error:
            write(("error", {"code": "TOOL_UNAVAILABLE", "message": error}))

    # shortcut: fixed sample report, replace with model-driven diagnosis when configured.
    if evidence and evidence["reason"] == "OOMKilled":
        source = "上一轮保存的样例事件" if reused else "本轮查询的样例事件"
        sections = [
            "### 排查结论\n\nPod 容器曾因内存耗尽被终止。\n\n",
            f"### 关键证据\n\n{source}记录了 "
            f"`{evidence['namespace']}/{evidence['pod']}` 的 `OOMKilled` 原因。\n\n",
            "### 待验证\n\n需要结合内存指标、容器内存限制和应用日志确认内存耗尽的原因。",
        ]
    else:
        sections = ["### 证据不足\n\n缺少可支持 OOM 判断的 Pod 事件，暂时无法判断重启原因。"]

    for section in sections:
        write(("token", {"content": section}))
    turn: Turn = {
        "message": state["message"],
        "report": "".join(sections),
        "tool_steps": steps,
        "error": error,
    }
    update: Diagnosis = {"turns": [*state.get("turns", []), turn]}
    if evidence:
        update["evidence"] = evidence
    return update


def build_graph(checkpointer):
    graph = StateGraph(Diagnosis)
    graph.add_node("diagnose", diagnose)
    graph.add_edge(START, "diagnose")
    graph.add_edge("diagnose", END)
    return graph.compile(checkpointer=checkpointer)
