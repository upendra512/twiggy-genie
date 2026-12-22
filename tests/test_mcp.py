from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from twiggy import db
from twiggy.app import app

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_mcp_wire(tmp_path,monkeypatch):
    monkeypatch.setattr(db,"engine",db.make_engine("sqlite:///"+str(tmp_path/"mcp.db")))
    with TestClient(app) as client:
        result=client.post("/api/eval/token",json={"diet":"veg","allergens":["peanut"],
                          "city":"Bengaluru","budget":500})
        assert result.status_code==200,result.text
        auth="Bearer "+result.json()["token"]
        headers={"Authorization":auth,"Accept":"application/json, text/event-stream"}
        request={"jsonrpc":"2.0","id":1,"method":"initialize","params":{
            "protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"test","version":"1"}}}
        assert client.post("/mcp",json=request,headers={"Accept":headers["Accept"]}).status_code==401
        response=client.post("/mcp",headers=headers,json=request)
        assert response.status_code==200,response.text
        protocol=response.json()["result"]["protocolVersion"]
        headers["MCP-Protocol-Version"]=protocol
        notify={"jsonrpc":"2.0","method":"notifications/initialized"}
        assert client.post("/mcp",headers=headers,json=notify).status_code in (200,202)
        response=client.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":2,"method":"tools/list"})
        assert response.status_code==200,response.text
        tools=response.json()["result"]["tools"]
        assert {t["name"] for t in tools}=={"search_restaurants","get_menu","add_to_cart","view_cart",
                   "preview_order","place_order","track_order","cancel_order"}
        assert all("inputSchema" in t and "outputSchema" in t for t in tools)
        response=client.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":3,"method":"tools/call",
                  "params":{"name":"view_cart","arguments":{}}})
        assert response.status_code==200,response.text
        output=response.json()["result"]
        assert not output.get("isError"),output
        assert output["structuredContent"]["items"]==[]
