import os
from datetime import UTC, datetime
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from fastmcp import Client
from kubernetes import client
from kubernetes.client.exceptions import ApiException

from server import mcp


class EventsTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, {
            "K8S_NAMESPACE": "oncallpal-test",
            "K8S_KUBECONFIG": "/unused/test-kubeconfig",
        }))
        self.enterContext(patch("server.config.load_kube_config"))
        self.api = self.enterContext(patch("server.client.CoreV1Api")).return_value
        self.api.read_namespaced_pod.return_value = client.V1Pod(
            metadata=client.V1ObjectMeta(uid="current-pod-uid")
        )

    async def get_events(self, namespace="oncallpal-test", pod="orders-demo"):
        async with Client(mcp) as mcp_client:
            result = await mcp_client.call_tool("get_pod_events", {"namespace": namespace, "pod": pod})
        return result.data

    async def test_event_scope_and_bounded_output(self):
        event = client.CoreV1Event(
            involved_object=client.V1ObjectReference(uid="current-pod-uid"),
            metadata=client.V1ObjectMeta(creation_timestamp=datetime(2026, 1, 1, tzinfo=UTC)),
            reason="FailedScheduling",
            message="x" * 600,
        )
        self.api.list_namespaced_event.return_value = client.CoreV1EventList(
            items=[event], metadata=client.V1ListMeta(_continue="another-page")
        )
        result = await self.get_events()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["events"][0]["reason"], "FailedScheduling")
        self.assertEqual(len(result["events"][0]["message"]), 500)
        self.assertTrue(result["truncated"])
        self.api.list_namespaced_event.assert_called_once_with(
            "oncallpal-test", field_selector="involvedObject.kind=Pod,involvedObject.uid=current-pod-uid",
            limit=20, _request_timeout=(2, 3),
        )

    async def test_forbidden_namespace_and_invalid_target_never_reach_kubernetes(self):
        self.assertEqual((await self.get_events(namespace="production"))["status"], "forbidden")
        self.assertEqual((await self.get_events(pod="../orders"))["status"], "invalid_target")
        self.api.read_namespaced_pod.assert_not_called()

    async def test_not_found_timeout_and_empty_events(self):
        for failure, expected in [
            (ApiException(status=404), "not_found"),
            (ApiException(status=403), "forbidden"),
            (TimeoutError(), "timeout"),
        ]:
            with self.subTest(expected=expected):
                self.api.read_namespaced_pod.side_effect = failure
                self.assertEqual((await self.get_events())["status"], expected)
        self.api.read_namespaced_pod.side_effect = None
        self.api.list_namespaced_event.return_value = client.CoreV1EventList(items=[])
        result = await self.get_events()
        self.assertEqual((result["status"], result["events"]), ("ok", []))
