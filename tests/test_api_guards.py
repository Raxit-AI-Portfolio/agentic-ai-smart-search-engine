"""Unit tests for the limits on API calls. No server is called."""

import pytest

from agentic_core.mcp_servers.api_server.backend import call_api
from agentic_core.nodes.api_node import _expand_paths


def test_plain_values_fill_the_path() -> None:
    """Ordinary values, also with a space, are filled in."""
    paths, remaining_inputs = _expand_paths("/payments/type/{payment_type}", {"payment_type": "Credit Card"})

    assert paths == ["/payments/type/Credit Card"]
    assert remaining_inputs == {}


@pytest.mark.parametrize("value", ["..", ".", "", "1/../../users", "1?x=1", "1#x", "%2e%2e", [1, ".."]])
def test_value_that_could_change_the_path_is_rejected(value: object) -> None:
    """A value that could reach another endpoint raises."""
    with pytest.raises(ValueError):
        _expand_paths("/orders/{order_id}", {"order_id": value})


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_write_method_is_refused(method: str) -> None:
    """Only GET leaves the API server."""
    with pytest.raises(ValueError):
        await call_api("customer", method, "/users/1", "Bearer token")
