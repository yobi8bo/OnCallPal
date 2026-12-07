import logging
import os
import re

from fastmcp import FastMCP
from kubernetes import client, config
from kubernetes.client.exceptions import ApiException
from urllib3.exceptions import TimeoutError as KubernetesTimeout

mcp = FastMCP("oncallpal-k8s")
logger = logging.getLogger(__name__)
NAME_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
EVENT_LIMIT = 20


@mcp.tool
def get_sample_pod_event() -> dict[str, str]:
    """Return a fixed pod event for local integration checks."""
    return {"namespace": "demo", "pod": "orders-demo", "reason": "OOMKilled"}


def read_pod_events(namespace: str, pod: str) -> dict:
    target = {"namespace": namespace, "pod": pod}
    if (
        not re.fullmatch(NAME_LABEL, namespace)
        or len(pod) > 253
        or not all(re.fullmatch(NAME_LABEL, label) for label in pod.split("."))
    ):
        return {**target, "status": "invalid_target"}

    allowed_namespace = os.getenv("K8S_NAMESPACE")
    kubeconfig = os.getenv("K8S_KUBECONFIG")
    if not allowed_namespace or not kubeconfig:
        return {**target, "status": "not_configured"}
    if namespace != allowed_namespace:
        return {**target, "status": "forbidden"}

    try:
        configuration = client.Configuration()
        configuration.retries = False
        config.load_kube_config(
            config_file=kubeconfig, client_configuration=configuration, persist_config=False
        )
        with client.ApiClient(configuration) as api_client:
            api = client.CoreV1Api(api_client)
            try:
                pod_uid = api.read_namespaced_pod(
                    pod, namespace, _request_timeout=(2, 3)
                ).metadata.uid
            except ApiException as exc:
                if exc.status == 404:
                    return {**target, "status": "not_found"}
                raise
            page = api.list_namespaced_event(
                namespace,
                field_selector=f"involvedObject.kind=Pod,involvedObject.uid={pod_uid}",
                limit=EVENT_LIMIT,
                _request_timeout=(2, 3),
            )
    except (TimeoutError, KubernetesTimeout):
        return {**target, "status": "timeout"}
    except ApiException as exc:
        if exc.status in (401, 403):
            return {**target, "status": "forbidden"}
        if exc.status in (408, 504):
            return {**target, "status": "timeout"}
        logger.warning("Kubernetes event query failed, HTTP status=%s", exc.status)
        return {**target, "status": "unavailable"}
    except Exception as exc:
        logger.warning("Kubernetes event query failed (%s)", type(exc).__name__)
        return {**target, "status": "unavailable"}

    events = []
    for event in page.items[:EVENT_LIMIT]:
        if event.involved_object.uid != pod_uid:
            continue
        timestamp = (
            (event.series.last_observed_time if event.series else None)
            or event.last_timestamp
            or event.event_time
            or event.metadata.creation_timestamp
        )
        events.append({
            "time": timestamp.isoformat() if timestamp else None,
            "reason": (event.reason or "")[:100],
            "message": (event.message or "")[:500],
        })
    events.sort(key=lambda event: event["time"] or "", reverse=True)
    # shortcut: return one bounded page, add pagination if a Pod regularly has more events.
    return {
        **target,
        "status": "ok",
        "events": events,
        "truncated": bool(page.metadata and page.metadata._continue),
    }


@mcp.tool
def get_pod_events(namespace: str, pod: str) -> dict:
    """Read events for the current Pod UID in the configured Kubernetes namespace."""
    return read_pod_events(namespace, pod)


if __name__ == "__main__":
    mcp.run(transport="http", host="0.0.0.0", port=8000)
