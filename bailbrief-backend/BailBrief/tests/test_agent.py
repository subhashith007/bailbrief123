import json
from types import SimpleNamespace

import pytest

from bailbrief.agent import BailBriefAgent
from bailbrief.api import create_app


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    return create_app({"TESTING": True, "BUNDLE_DIR": str(tmp_path / "missing_bundle")})


@pytest.fixture
def client(app):
    return app.test_client()


def tools_used(body):
    return [step["tool"] for step in body["steps"] if step.get("type") == "tool"]


def test_agent_explains_a_case_with_visible_steps(client):
    body = client.post("/api/agent", json={"goal": "Why was bail refused in case 245?"}).get_json()
    assert body["kind"] == "agent"
    assert body["planner"] == "rules"
    assert tools_used(body)[:2] == ["get_case", "explain_case"]
    assert "245" in body["answer"]
    assert body["actions"][0]["route"].startswith("#/explain")


def test_agent_compares_two_cases(client):
    body = client.post("/api/agent", json={"goal": "Compare case 245 and case 118"}).get_json()
    assert "compare_cases" in tools_used(body)
    assert body["actions"] == [{"type": "navigate", "route": "#/compare?a=245&b=118"}]


def test_agent_searches_when_no_case_number(client):
    body = client.post("/api/agent", json={"goal": "Find a case about prolonged custody and slow trial"}).get_json()
    assert tools_used(body)[0] == "search_cases"
    assert body["steps"][0]["result"]["matches"]


def test_agent_stats_and_guide(client):
    stats = client.post("/api/agent", json={"goal": "How many cases granted bail?"}).get_json()
    assert tools_used(stats)[0] == "case_stats"
    guide = client.post("/api/agent", json={"goal": "What is anticipatory bail?"}).get_json()
    assert tools_used(guide)[0] == "bail_guide"
    assert "Anticipatory" in guide["answer"]


def test_agent_refuses_personal_advice(client):
    body = client.post("/api/agent", json={"goal": "Will I get bail in my case? What should I do?"}).get_json()
    assert body["kind"] == "declined"
    assert body["steps"] == []


def test_agent_rejects_bad_body(client):
    assert client.post("/api/agent", data="x").status_code == 400
    assert client.post("/api/agent", json={"goal": 5}).status_code == 400
    assert client.post("/api/agent", json={"goal": ""}).get_json()["kind"] == "empty"
    assert len(client.get("/api/agent/tools").get_json()) == 7


class FakeCompletions:
    """Plays a scripted tool-calling conversation like Groq would."""

    def __init__(self):
        self.turn = 0

    def create(self, **kwargs):
        self.turn += 1
        if self.turn == 1:
            call = SimpleNamespace(id="c1", function=SimpleNamespace(name="get_case", arguments=json.dumps({"case_id": "118"})))
            msg = SimpleNamespace(content="I will read case 118.", tool_calls=[call])
        elif self.turn == 2:
            assert kwargs["messages"][-1]["role"] == "tool"
            call = SimpleNamespace(id="c2", function=SimpleNamespace(name="open_page", arguments='{"page": "case", "case_id": "118"}'))
            msg = SimpleNamespace(content="", tool_calls=[call])
        else:
            msg = SimpleNamespace(content="Case 118 was granted bail with conditions.", tool_calls=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


class FakeGroq:
    def __init__(self):
        self.chat = SimpleNamespace(completions=FakeCompletions())

    def with_options(self, **_):
        return self


def test_llm_planner_runs_tool_loop(app):
    agent = BailBriefAgent(app.extensions["bailbrief_service"], client=FakeGroq())
    body = agent.run("Tell me about case 118")
    assert body["planner"] == "llm"
    assert tools_used(body) == ["get_case", "open_page"]
    assert body["actions"] == [{"type": "navigate", "route": "#/case/118"}]
    assert body["answer"].startswith("Case 118")


def test_llm_failure_falls_back_to_rules(app):
    class Broken(FakeGroq):
        def with_options(self, **_):
            raise RuntimeError("down")

    body = BailBriefAgent(app.extensions["bailbrief_service"], client=Broken()).run("Explain case 245")
    assert body["planner"] == "rules"
    assert body["steps"][0]["type"] == "note"
    assert "get_case" in tools_used(body)
