from fastmcp import FastMCP

mcp = FastMCP("oncallpal-k8s")


@mcp.tool
def get_sample_pod_event() -> dict[str, str]:
    """Return a fixed pod event for local integration checks."""
    return {"namespace": "demo", "pod": "orders-demo", "reason": "OOMKilled"}


if __name__ == "__main__":
    mcp.run(transport="http", host="0.0.0.0", port=8000)
