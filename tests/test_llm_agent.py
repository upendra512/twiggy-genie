import json
from types import SimpleNamespace
import pytest
from twiggy import agent

class Remote:
    def __init__(self):
        self.calls=[]
    async def describe(self):
        return [SimpleNamespace(name=name,description="",inputSchema={"type":"object"})
                for name in ["add_to_cart","view_cart","place_order","preview_order"]]
    async def call(self,name,args):
        self.calls.append((name,args))
        cart={"items":[{"quantity":1,"name":"Test meal"}],"total":200,"eta_minutes":25}
        if name=="preview_order":
            return {**cart,"confirmation_id":"server-secret","requires_high_value_confirmation":False}
        return cart

class Reply:
    def __init__(self,message):
        self.message=message
    def raise_for_status(self):
        pass
    def json(self):
        return {"choices":[{"message":self.message}],"usage":{"prompt_tokens":10,"completion_tokens":5}}

class FakeProvider:
    def __init__(self,messages):
        self.messages=iter(messages)
        self.sent=[]
    async def __aenter__(self):
        return self
    async def __aexit__(self,*args):
        pass
    async def post(self,url,**kwargs):
        self.sent.append(kwargs["json"])
        return Reply(next(self.messages))

@pytest.fixture
def profile():
    return {"city":"Bengaluru","diet":"veg","allergens":["peanut"],"budget":500,
            "address":"private address","recent_dishes":[]}

@pytest.mark.asyncio
async def test_llm_cannot_invoke_checkout_or_report_it_placed(monkeypatch,profile):
    provider=FakeProvider([
        {"tool_calls":[{"id":"1","type":"function","function":{"name":"place_order","arguments":"{}"}}]},
        {"content":"Order placed successfully."}
    ])
    for name in ("LLM_BASE_URL","LLM_API_KEY","LLM_MODEL"):
        monkeypatch.setenv(name,"test")
    monkeypatch.setattr(agent.httpx,"AsyncClient",lambda **kwargs:provider)
    remote=Remote()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    output=await agent.llm(turn,"order immediately",profile)
    assert not remote.calls
    assert "not placed" in output
    assert "private address" not in str(provider.sent)
    assert all(t["function"]["name"]!="place_order" for t in provider.sent[0]["tools"])

@pytest.mark.asyncio
async def test_llm_cart_mutation_creates_preview_not_order(monkeypatch,profile):
    provider=FakeProvider([
        {"tool_calls":[{"id":"1","type":"function","function":{"name":"add_to_cart","arguments":json.dumps({"dish_id":"d1"})}}]},
        {"content":"Ready."}
    ])
    for name in ("LLM_BASE_URL","LLM_API_KEY","LLM_MODEL"):
        monkeypatch.setenv(name,"test")
    monkeypatch.setattr(agent.httpx,"AsyncClient",lambda **kwargs:provider)
    remote=Remote()
    state=agent.ChatState()
    state.guard_allergens={"peanut"}
    events=[]
    turn=agent.Turn(state,remote,events.append)
    output=await agent.llm(turn,"order veg food",profile)
    assert [name for name,_ in remote.calls]==["add_to_cart","preview_order"]
    assert remote.calls[0][1]["exclude_allergens"]==["peanut"]
    assert state.pending=="server-secret"
    assert "Reply yes" in output
    assert "server-secret" not in str(events)
    assert turn.provider_requests==2


def test_llm_configuration_diagnostics_never_expose_values(monkeypatch):
    for name in agent.LLM_ENV:
        monkeypatch.delenv(name,raising=False)
    assert set(agent.missing_llm_settings())==set(agent.LLM_ENV)
    monkeypatch.setenv("LLM_API_KEY","fake-secret-not-for-logs")
    monkeypatch.setenv("LLM_MODEL","   ")
    assert agent.missing_llm_settings()==["LLM_MODEL","LLM_BASE_URL"]
    monkeypatch.setenv("LLM_MODEL","model")
    monkeypatch.setenv("LLM_BASE_URL","https://example.test")
    assert agent.missing_llm_settings()==[]


def test_provider_failure_diagnostics_only_report_status():
    import httpx
    request=httpx.Request("POST","https://example.test",headers={"Authorization":"Bearer secret"})
    response=httpx.Response(429,text="private provider error detail",request=request)
    error=httpx.HTTPStatusError("private detail",request=request,response=response)
    assert agent.provider_error_code(error)=="http_429"
    assert agent.provider_error_code(httpx.ConnectTimeout("private detail"))=="transport_error"
    assert agent.provider_error_code(ValueError("private detail"))=="invalid_provider_response"
