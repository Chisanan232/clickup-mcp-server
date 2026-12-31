"""
Partial-update tools must send only the fields the caller supplied (SPE-414).

Each test drives the real MCP tool and the real ``ClickUpAPIClient`` over an
``httpx.MockTransport`` and asserts the full PUT body, so no placeholder value
(``private=false``, ``name="temp"``, ``billable=false`` ...) can leak through.
No network access and no real token are involved.
"""

import json
from typing import Any
from unittest.mock import patch

import httpx
import pytest

from clickup_mcp.client import ClickUpAPIClient
from clickup_mcp.mcp_server.goal import goal_update
from clickup_mcp.mcp_server.models.inputs.goal import GoalUpdateInput
from clickup_mcp.mcp_server.models.inputs.space import SpaceUpdateInput
from clickup_mcp.mcp_server.models.inputs.time import TimeEntryUpdateInput
from clickup_mcp.mcp_server.space import space_update
from clickup_mcp.mcp_server.time import time_entry_update

FAKE_TOKEN = "pk_fake_dummy_token"


def _client_capturing(response_json: dict[str, Any]) -> tuple[ClickUpAPIClient, list[httpx.Request]]:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=response_json)

    client = ClickUpAPIClient(api_token=FAKE_TOKEN, max_retries=0)
    client._client = httpx.AsyncClient(
        base_url="https://api.clickup.com/api/v2",
        headers=client._headers,
        transport=httpx.MockTransport(handler),
    )
    return client, captured


def _only_put_body(captured: list[httpx.Request], path: str) -> dict[str, Any]:
    assert len(captured) == 1
    assert captured[0].method == "PUT"
    assert captured[0].url.path.endswith(path)
    body: dict[str, Any] = json.loads(captured[0].content)
    return body


SPACE_RESP = {"id": "s1", "name": "N", "private": True}
GOAL_RESP = {"goal": {"id": "g1", "team_id": "t1", "name": "G"}}
TIME_RESP = {"data": {"id": "e1", "task_id": "t", "user_id": 1, "team_id": "t1", "duration": 1}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"name": "Renamed"}, {"name": "Renamed"}),
        ({"private": False}, {"private": False}),
        ({"private": True}, {"private": True}),
        ({"multiple_assignees": False}, {"multiple_assignees": False}),
        (
            {"name": "X", "private": False, "multiple_assignees": True},
            {"name": "X", "private": False, "multiple_assignees": True},
        ),
    ],
)
async def test_space_update_sends_only_supplied_fields(kwargs: dict[str, Any], expected: dict[str, Any]) -> None:
    client, captured = _client_capturing(SPACE_RESP)
    with patch("clickup_mcp.mcp_server.space.ClickUpAPIClientFactory.get", return_value=client):
        await space_update(SpaceUpdateInput(space_id="s1", **kwargs))
    assert _only_put_body(captured, "/space/s1") == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"description": "d"}, {"description": "d"}),
        ({"status": "completed"}, {"status": "completed"}),
        ({"owners": []}, {"owners": []}),
        ({"name": "Real"}, {"name": "Real"}),
    ],
)
async def test_goal_update_sends_only_supplied_fields(kwargs: dict[str, Any], expected: dict[str, Any]) -> None:
    client, captured = _client_capturing(GOAL_RESP)
    with patch("clickup_mcp.mcp_server.goal.ClickUpAPIClientFactory.get", return_value=client):
        await goal_update(GoalUpdateInput(goal_id="g1", **kwargs))
    body = _only_put_body(captured, "/goal/g1")
    assert body == expected
    assert "temp" not in json.dumps(body)


@pytest.mark.asyncio
async def test_time_entry_update_does_not_force_billable_false() -> None:
    client, captured = _client_capturing(TIME_RESP)
    with patch("clickup_mcp.mcp_server.time.ClickUpAPIClientFactory.get", return_value=client):
        await time_entry_update(TimeEntryUpdateInput(team_id="t1", time_entry_id="e1", duration=7200000))
    assert _only_put_body(captured, "/time_entries/e1") == {"duration": 7200000}
