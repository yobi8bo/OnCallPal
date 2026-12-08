import os
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.diagnosis import POD_EVENTS_TOOL, SAMPLE_TOOL, build_graph

SAMPLE = {"namespace": "demo", "pod": "orders-demo", "reason": "OOMKilled"}
CONFIG = {"configurable": {"thread_id": "test-thread"}}


class DiagnosisTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, {"K8S_NAMESPACE": ""}))
        self.model = Mock()
        self.plan = self.model.bind_tools.return_value.ainvoke = AsyncMock()
        self.plan.return_value = AIMessage(
            content="", tool_calls=[{"name": SAMPLE_TOOL, "args": {}, "id": "tool-1"}]
        )
        self.graph = build_graph(InMemorySaver(), self.model)

    async def run_turn(self, message):
        return [
            event async for event in self.graph.astream(
                {"message": message, "run_id": "run-1"}, CONFIG, stream_mode="custom"
            )
        ]

    @patch("app.diagnosis.read_sample_event", new_callable=AsyncMock, return_value=SAMPLE)
    async def test_tool_report_and_follow_up(self, read_sample):
        async def stream(messages):
            self.assertIsInstance(messages[-1], ToolMessage)
            self.assertIn("OOMKilled", messages[-1].content)
            yield AIMessageChunk(content="样例事件记录了 ")
            yield AIMessageChunk(content="OOMKilled。")

        self.model.astream.side_effect = stream
        events = await self.run_turn("orders-demo Pod 反复重启")
        self.assertEqual([name for name, _ in events], ["tool_start", "tool_end", "token", "token"])

        self.plan.return_value = AIMessage(content="依据是上一轮的 OOMKilled 事件。")
        events = await self.run_turn("哪条证据支持这个判断？")
        self.assertEqual([name for name, _ in events], ["token"])
        self.assertIn("OOMKilled", self.plan.call_args.args[0][0].content)
        read_sample.assert_awaited_once()
        state = await self.graph.aget_state(CONFIG)
        self.assertEqual(len(state.values["turns"]), 2)

    @patch("app.diagnosis.read_sample_event", new_callable=AsyncMock)
    async def test_no_tool_selected_for_other_pod(self, read_sample):
        self.plan.return_value = AIMessage(content="样例没有该 Pod 的事件。")
        events = await self.run_turn("排查 payments-demo")
        self.assertEqual([name for name, _ in events], ["token"])
        read_sample.assert_not_awaited()

    @patch("app.diagnosis.call_mcp", new_callable=AsyncMock)
    async def test_linux_diagnosis_prompt_in_sample_and_cluster_modes(self, call_mcp):
        for namespace in ("", "demo"):
            with self.subTest(namespace=namespace), patch.dict(os.environ, {"K8S_NAMESPACE": namespace}):
                self.plan.return_value = AIMessage(content="请提供服务名称和启动报错。")
                events = await self.run_turn("Linux 服务启动失败")
                messages = self.plan.call_args.args[0]
                self.assertIn("Linux 服务启动失败时，先确认服务名和启动报错", messages[0].content)
                self.assertIn("只有用户明确在排查 Kubernetes Pod", messages[0].content)
                self.assertEqual(events, [("token", {"content": "请提供服务名称和启动报错。"})])
        call_mcp.assert_not_awaited()

    @patch("app.diagnosis.read_sample_event", new_callable=AsyncMock, side_effect=TimeoutError)
    async def test_tool_timeout(self, read_sample):
        events = await self.run_turn("orders-demo Pod 反复重启")
        self.assertEqual([name for name, _ in events], ["tool_start", "tool_end", "error", "token"])
        self.assertEqual(events[2][1]["code"], "TOOL_UNAVAILABLE")
        self.assertIn("证据不足", events[3][1]["content"])

    async def test_model_failure(self):
        self.plan.side_effect = TimeoutError
        events = await self.run_turn("orders-demo Pod 反复重启")
        self.assertEqual(events[0][1]["code"], "MODEL_UNAVAILABLE")
        state = await self.graph.aget_state(CONFIG)
        self.assertTrue(state.values["turns"][0]["error"])


    async def test_model_rate_limit_and_gateway_errors(self):
        for status, code in [(429, "MODEL_RATE_LIMITED"), (502, "MODEL_UPSTREAM_ERROR")]:
            with self.subTest(status=status):
                error = RuntimeError("private provider response")
                error.status_code = status
                self.plan.side_effect = error
                with self.assertLogs("app.diagnosis", level="WARNING") as logs:
                    events = await self.run_turn("orders-demo Pod 反复重启")
                self.assertEqual(events[0][1]["code"], code)
                self.assertIn(str(status), logs.output[0])
                self.assertNotIn("private provider response", repr((events, logs.output)))


    @patch("app.diagnosis.call_mcp", new_callable=AsyncMock)
    async def test_cluster_tool_forwards_target_and_distinguishes_results(self, call_mcp):
        self.enterContext(patch.dict(os.environ, {"K8S_NAMESPACE": "demo"}))
        target = {"namespace": "demo", "pod": "orders-demo"}
        self.plan.return_value = AIMessage(
            content="", tool_calls=[{"name": POD_EVENTS_TOOL, "args": target, "id": "tool-1"}]
        )

        async def stream(messages):
            self.assertIn('"events": []', messages[-1].content)
            yield AIMessageChunk(content="未查到事件。")

        self.model.astream.side_effect = stream
        call_mcp.return_value = {**target, "status": "ok", "events": []}
        events = await self.run_turn("排查 demo/orders-demo")
        call_mcp.assert_awaited_once_with(POD_EVENTS_TOOL, target)
        self.assertEqual(events[0][1]["args"], target)
        self.assertEqual(events[1][1]["summary"], "返回 0 条事件")
        self.assertEqual(events[2][1]["content"], "未查到事件。")

        for status, code in [
            ("forbidden", "K8S_FORBIDDEN"),
            ("not_found", "K8S_POD_NOT_FOUND"),
            ("timeout", "K8S_TIMEOUT"),
        ]:
            with self.subTest(status=status):
                call_mcp.return_value = {**target, "status": status}
                events = await self.run_turn("重新查询 demo/orders-demo")
                self.assertEqual(events[1][1]["status"], "error")
                self.assertEqual(events[2][1]["code"], code)
