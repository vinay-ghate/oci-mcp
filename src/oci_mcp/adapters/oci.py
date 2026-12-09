"""Oracle Cloud adapter (OCI CLI). Read-only: resources and cost. Credentials stay in the
OCI CLI's own config (~/.oci/config or instance principals), never in this server."""

import re
from datetime import date
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from oci_mcp.adapters.common import check_name, parse_json
from oci_mcp.errors import ToolFailure
from oci_mcp.executor import ensure_ok
from oci_mcp.runtime import Runtime

ADAPTER = "oci"
READ_ONLY = ToolAnnotations(read_only_hint=True)
OCID_RE = re.compile(
    r"ocid1\.[a-z0-9_]{1,30}\.[a-z0-9]{1,30}\.[A-Za-z0-9_-]{0,30}\.[a-z0-9]{10,100}"
)
NAME_RE = re.compile(r"[A-Za-z0-9._\-]{1,256}")
INSTANCE_STATES = Literal[
    "PROVISIONING", "RUNNING", "STARTING", "STOPPING", "STOPPED", "TERMINATED"
]


def _pick(item: dict[str, Any], fields: dict[str, str]) -> dict[str, Any]:
    return {out: item.get(src) for out, src in fields.items()}


def _day(value: str, what: str) -> str:
    try:
        return f"{date.fromisoformat(value).isoformat()}T00:00:00Z"
    except ValueError:
        raise ToolFailure("invalid_input", f"{what} must be a date like 2026-01-31") from None


def register(mcp: MCPServer, rt: Runtime) -> None:
    async def _oci(argv: list[str], what: str) -> Any:
        res = ensure_ok(await rt.executor.run(["oci", *argv, "--output", "json"]), what)
        if not res.stdout.strip():
            return []  # the CLI prints nothing for empty lists
        return parse_json(res, what).get("data", [])

    def _ocid(value: str, what: str) -> str:
        return check_name(value, OCID_RE, what)

    async def _namespace(namespace: str | None) -> str:
        if namespace:
            return check_name(namespace, NAME_RE, "namespace")
        data = await _oci(["os", "ns", "get"], "oci os ns get")
        if not isinstance(data, str) or not data:
            raise ToolFailure("bad_output", "could not determine the object storage namespace")
        return data

    @mcp.tool(name="oci_list_compartments", annotations=READ_ONLY)
    @rt.guarded("oci_list_compartments", scope="read", adapter=ADAPTER)
    async def oci_list_compartments(compartment_id: str) -> list[dict[str, Any]]:
        """List compartments under a parent (use the tenancy OCID for all of them), including
        nested ones."""
        argv = ["iam", "compartment", "list", "--compartment-id", _ocid(compartment_id, "OCID")]
        data = await _oci([*argv, "--compartment-id-in-subtree", "true", "--all"], "oci iam")
        fields = {
            "name": "name",
            "id": "id",
            "state": "lifecycle-state",
            "description": "description",
        }
        return [_pick(i, fields) for i in data]

    @mcp.tool(name="oci_list_instances", annotations=READ_ONLY)
    @rt.guarded("oci_list_instances", scope="read", adapter=ADAPTER)
    async def oci_list_instances(
        compartment_id: str, state: INSTANCE_STATES | None = None
    ) -> list[dict[str, Any]]:
        """List compute instances in a compartment, optionally only in one lifecycle state."""
        argv = ["compute", "instance", "list", "--compartment-id", _ocid(compartment_id, "OCID")]
        if state:
            argv += ["--lifecycle-state", state]
        data = await _oci([*argv, "--all"], "oci compute instance list")
        fields = {
            "name": "display-name", "id": "id", "state": "lifecycle-state", "shape": "shape",
            "region": "region", "availability_domain": "availability-domain",
            "created": "time-created",
        }  # fmt: skip
        return [_pick(i, fields) for i in data]

    @mcp.tool(name="oci_list_volumes", annotations=READ_ONLY)
    @rt.guarded("oci_list_volumes", scope="read", adapter=ADAPTER)
    async def oci_list_volumes(compartment_id: str) -> list[dict[str, Any]]:
        """List block volumes in a compartment with size and state."""
        argv = ["bv", "volume", "list", "--compartment-id", _ocid(compartment_id, "OCID"), "--all"]
        data = await _oci(argv, "oci bv volume list")
        fields = {"name": "display-name", "id": "id", "state": "lifecycle-state",
                  "size_gb": "size-in-gbs", "created": "time-created"}  # fmt: skip
        return [_pick(i, fields) for i in data]

    @mcp.tool(name="oci_list_buckets", annotations=READ_ONLY)
    @rt.guarded("oci_list_buckets", scope="read", adapter=ADAPTER)
    async def oci_list_buckets(
        compartment_id: str, namespace: str | None = None
    ) -> list[dict[str, Any]]:
        """List object storage buckets in a compartment. The namespace is looked up when omitted."""
        ns = await _namespace(namespace)
        argv = ["os", "bucket", "list", "--namespace-name", ns]
        argv += ["--compartment-id", _ocid(compartment_id, "OCID"), "--all"]
        data = await _oci(argv, "oci os bucket list")
        return [_pick(i, {"name": "name", "created": "time-created"}) for i in data]

    @mcp.tool(name="oci_list_objects", annotations=READ_ONLY)
    @rt.guarded("oci_list_objects", scope="read", adapter=ADAPTER)
    async def oci_list_objects(
        bucket: str,
        namespace: str | None = None,
        prefix: str | None = None,
        limit: Annotated[int, Field(ge=1, le=1000)] = 100,
    ) -> list[dict[str, Any]]:
        """List objects in a bucket (name, size, modified), optionally under a prefix. This
        also serves as the way to browse a bucket as folders."""
        ns = await _namespace(namespace)
        argv = ["os", "object", "list", "--namespace-name", ns]
        argv += ["--bucket-name", check_name(bucket, NAME_RE, "bucket name"), "--limit", str(limit)]
        if prefix:
            if prefix.startswith("-") or len(prefix) > 1024 or "\x00" in prefix:
                raise ToolFailure("invalid_input", "invalid prefix")
            argv += ["--prefix", prefix]
        data = await _oci(argv, "oci os object list")
        if isinstance(data, dict):  # some CLI versions wrap the list
            data = data.get("objects", [])
        fields = {"name": "name", "size_bytes": "size", "modified": "time-modified"}
        return [_pick(i, fields) for i in data]

    @mcp.tool(name="oci_cost_summary", annotations=READ_ONLY)
    @rt.guarded("oci_cost_summary", scope="read", adapter=ADAPTER)
    async def oci_cost_summary(
        tenant_id: str,
        start_date: str,
        end_date: str,
        granularity: Literal["DAILY", "MONTHLY"] = "DAILY",
        group_by: Literal["service", "compartmentName", "resourceId"] | None = "service",
    ) -> list[dict[str, Any]]:
        """Cost for a date range (YYYY-MM-DD, end exclusive), grouped by service by default.
        `tenant_id` is the tenancy OCID."""
        start, end = _day(start_date, "start_date"), _day(end_date, "end_date")
        if start >= end:
            raise ToolFailure("invalid_input", "start_date must be before end_date")
        argv = ["usage-api", "usage-summary", "request-summarized-usages"]
        argv += ["--tenant-id", _ocid(tenant_id, "tenant OCID")]
        argv += ["--time-usage-started", start, "--time-usage-ended", end]
        argv += ["--granularity", granularity, "--query-type", "COST"]
        if group_by:
            argv += ["--group-by", f'["{group_by}"]']
        data = await _oci(argv, "oci usage-api")
        if isinstance(data, dict):
            data = data.get("items", [])
        fields = {
            "service": "service",
            "compartment": "compartment-name",
            "cost": "computed-amount",
            "unit": "unit",
            "currency": "currency",
            "start": "time-usage-started",
        }
        return [_pick(i, fields) for i in data]
