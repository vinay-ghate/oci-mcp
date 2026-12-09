import json
from collections.abc import Callable

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from oci_mcp.runtime import Runtime
from oci_mcp.server import build_server
from tests.conftest import call
from tests.fakes import FakeExecutor

COMP = "ocid1.compartment.oc1..aaaaaaaabbbbbbbbcccccccc"
TENANCY = "ocid1.tenancy.oc1..aaaaaaaabbbbbbbbcccccccc"


def data(payload: object) -> str:
    return json.dumps({"data": payload})


async def test_list_instances(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(
        ["oci", "compute", "instance", "list"],
        stdout=data(
            [
                {
                    "display-name": "web",
                    "id": "ocid1.instance.x",
                    "lifecycle-state": "RUNNING",
                    "shape": "VM.Standard.E4.Flex",
                    "extra": "dropped",
                }
            ]
        ),
    )
    as_user({"read"})
    out = await call(build_server(rt), "oci_list_instances", compartment_id=COMP, state="RUNNING")
    assert out[0]["name"] == "web" and out[0]["state"] == "RUNNING" and "extra" not in out[0]
    assert executor.commands()[0] == (
        "oci",
        "compute",
        "instance",
        "list",
        "--compartment-id",
        COMP,
        "--lifecycle-state",
        "RUNNING",
        "--all",
        "--output",
        "json",
    )
    assert executor.calls[0][1] is False


async def test_empty_cli_output_means_empty_list(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    assert await call(build_server(rt), "oci_list_volumes", compartment_id=COMP) == []


@pytest.mark.parametrize("ocid", ["", "not-an-ocid", COMP + "; rm -rf /", "--help"])
async def test_ocid_is_validated(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object], ocid: str
) -> None:
    as_user({"read"})
    with pytest.raises(ToolError, match="invalid OCID"):
        await call(build_server(rt), "oci_list_instances", compartment_id=ocid)
    assert executor.calls == []


async def test_invalid_state_rejected(rt: Runtime, as_user: Callable[..., object]) -> None:
    as_user({"read"})
    with pytest.raises(ToolError):
        await call(build_server(rt), "oci_list_instances", compartment_id=COMP, state="DELETING")


async def test_cli_failure_is_reported(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["oci"], stderr="NotAuthenticated", returncode=1)
    as_user({"read"})
    with pytest.raises(ToolError, match="NotAuthenticated"):
        await call(build_server(rt), "oci_list_compartments", compartment_id=TENANCY)


async def test_cli_missing(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["oci"], returncode=127)
    as_user({"read"})
    with pytest.raises(ToolError, match="not_installed"):
        await call(build_server(rt), "oci_list_compartments", compartment_id=TENANCY)


async def test_buckets_look_up_namespace(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["oci", "os", "ns", "get"], stdout=data("mytenancy"))
    executor.on(
        ["oci", "os", "bucket", "list"], stdout=data([{"name": "backups", "time-created": "t"}])
    )
    as_user({"read"})
    out = await call(build_server(rt), "oci_list_buckets", compartment_id=COMP)
    assert out == [{"name": "backups", "created": "t"}]
    assert "mytenancy" in executor.commands()[1]


async def test_list_objects_prefix_and_limit(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(
        ["oci", "os", "object", "list"],
        stdout=data([{"name": "logs/a.txt", "size": 10, "time-modified": "t"}]),
    )
    as_user({"read"})
    mcp = build_server(rt)
    out = await call(
        mcp, "oci_list_objects", bucket="backups", namespace="ns1", prefix="logs/", limit=5
    )
    assert out == [{"name": "logs/a.txt", "size_bytes": 10, "modified": "t"}]
    cmd = executor.commands()[0]
    assert cmd[cmd.index("--prefix") + 1] == "logs/" and cmd[cmd.index("--limit") + 1] == "5"
    with pytest.raises(ToolError, match="invalid prefix"):
        await call(mcp, "oci_list_objects", bucket="b", namespace="n", prefix="--force")
    with pytest.raises(ToolError, match="invalid bucket name"):
        await call(mcp, "oci_list_objects", bucket="b;x", namespace="n")


async def test_cost_summary(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(
        ["oci", "usage-api"],
        stdout=data(
            {"items": [{"service": "Compute", "computed-amount": 12.5, "currency": "USD"}]}
        ),
    )
    as_user({"read"})
    out = await call(
        build_server(rt),
        "oci_cost_summary",
        tenant_id=TENANCY,
        start_date="2026-01-01",
        end_date="2026-02-01",
        granularity="MONTHLY",
    )
    assert out[0]["service"] == "Compute" and out[0]["cost"] == 12.5
    cmd = executor.commands()[0]
    assert cmd[cmd.index("--time-usage-started") + 1] == "2026-01-01T00:00:00Z"
    assert cmd[cmd.index("--group-by") + 1] == '["service"]'


@pytest.mark.parametrize(
    ("start", "end"),
    [("01/01/2026", "2026-02-01"), ("2026-02-01", "2026-01-01"), ("2026-01-01", "x")],
)
async def test_cost_summary_validates_dates(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object], start: str, end: str
) -> None:
    as_user({"read"})
    with pytest.raises(ToolError, match="date|before"):
        await call(
            build_server(rt), "oci_cost_summary", tenant_id=TENANCY, start_date=start, end_date=end
        )
    assert executor.calls == []


async def test_oci_adapter_can_be_withheld(rt: Runtime, as_user: Callable[..., object]) -> None:
    as_user({"admin"}, adapters={"host"})
    with pytest.raises(ToolError, match="'oci' adapter"):
        await call(build_server(rt), "oci_list_instances", compartment_id=COMP)
