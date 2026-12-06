"""A preparation-owned HTTP client must close in its own still-running loop."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.modules.teaching_flow.classroom import llm, preprocess, run, script_gen


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True])
async def test_preparation_awaits_owned_client_close_even_on_error(monkeypatch, fails):
    events = []
    loop = asyncio.get_running_loop()

    class Client:
        async def close(self):
            await asyncio.sleep(0)
            assert asyncio.get_running_loop() is loop and not loop.is_closed()
            events.append("closed")

    instance = object.__new__(llm.LLM)
    instance.client = Client()
    monkeypatch.setattr(llm, "LLM", lambda settings: instance)
    monkeypatch.setattr(preprocess, "_enter", lambda *args: None)
    monkeypatch.setattr(preprocess, "_log", lambda *args: None)
    monkeypatch.setattr(preprocess, "_merge_partial", lambda plan, *args: plan)

    async def plan(*args, **kwargs):
        events.append("planned")
        if fails:
            raise RuntimeError("controlled preparation failure")
        return SimpleNamespace(units=["unit"], warnings=[])

    monkeypatch.setattr(script_gen, "plan_llm", plan)
    if fails:
        with pytest.raises(RuntimeError, match="controlled preparation failure"):
            await preprocess._stage_plan({}, object(), object(), None)
    else:
        await preprocess._stage_plan({}, object(), object(), None)
    assert events == ["planned", "closed"]


def test_route_requests_create_and_close_clients_in_separate_owning_loops(monkeypatch):
    clients = []

    class OwnedClient:
        def __init__(self, settings):
            self.loop = asyncio.get_running_loop()
            self.closed = False
            clients.append(self)

        async def chat(self, messages, **kwargs):
            assert asyncio.get_running_loop() is self.loop
            if messages[-1]["content"] == "fail":
                raise RuntimeError("route failed")
            return "{}"

        async def aclose(self):
            await asyncio.sleep(0)
            assert asyncio.get_running_loop() is self.loop and not self.loop.is_closed()
            self.closed = True

    monkeypatch.setattr(llm, "LLM", OwnedClient)
    polish = run._route_polisher(object())
    assert polish("first") == "{}"
    with pytest.raises(RuntimeError, match="route failed"):
        polish("fail")
    assert len(clients) == 2 and clients[0].loop is not clients[1].loop
    assert all(client.closed for client in clients)
