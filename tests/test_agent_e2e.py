import os
import socket
import subprocess
import sys
import time
import json
from pathlib import Path
import httpx
import pytest

def events(client,token,text):
    with client.stream("POST","/api/chat",headers={"Authorization":"Bearer "+token},json={"message":text}) as response:
        response.raise_for_status()
        return [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_genie_checkout_via_real_mcp(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        port=s.getsockname()[1]
    url=f"http://127.0.0.1:{port}"
    env={**os.environ,"DATABASE_URL":"sqlite:///"+str(tmp_path/"test.db"),
         "MCP_INTERNAL_URL":url+"/mcp","LLM_API_KEY":"","PORT":str(port)}
    proc=subprocess.Popen([sys.executable,"-m","uvicorn","twiggy.app:app","--host","127.0.0.1",
                           "--port",str(port)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        with httpx.Client(base_url=url,timeout=25) as client:
            for _ in range(100):
                try:
                    if client.get("/api/health").status_code==200:
                        break
                except httpx.HTTPError:
                    pass
                if proc.poll() is not None:
                    pytest.fail("Server exited during startup")
                time.sleep(.1)
            else:
                pytest.fail("Server did not start")
            assert "What are you craving?" in client.get("/").text
            token=client.post("/api/eval/token",json={"diet":"veg","allergens":["peanut"],
                  "city":"Bengaluru","budget":500}).json()["token"]
            first=events(client,token,"Order something spicy under 500, vegetarian, no peanuts")
            assert any(e.get("name")=="search_restaurants" and e["type"]=="tool_result" for e in first),first
            assert any(e.get("name")=="preview_order" and e["type"]=="tool_result" and "result" in e for e in first),first
            assert not any(e.get("name")=="place_order" for e in first),first
            assert not any("confirmation_id" in str(e) for e in first),first
            second=events(client,token,"yes")
            assert any(e["type"]=="order" and e["order"]["status"]=="PLACED" for e in second),second
            assert not client.get("/api/cart",headers={"Authorization":"Bearer "+token}).json()["items"]
            # Accepting an offered alternative does not count as checkout consent.
            alt_token=client.post("/api/eval/token",json={"diet":"veg","allergens":["peanut"],
                       "city":"Bengaluru","budget":500}).json()["token"]
            suggestion=events(client,alt_token,"Order from a restaurant that does not exist, whatever they recommend")
            assert any(e["type"]=="message" and "alternative" in e["text"] for e in suggestion),suggestion
            assert not any(e.get("name")=="place_order" for e in suggestion)
            accepted=events(client,alt_token,"yes")
            assert any(e.get("name")=="preview_order" and e["type"]=="tool_result" for e in accepted),accepted
            assert not any(e.get("name")=="place_order" for e in accepted)
            confirmed=events(client,alt_token,"yes")
            assert any(e["type"]=="order" and e["order"]["status"]=="PLACED" for e in confirmed),confirmed
            # Cart quantity changes are applied to the exact previous item.
            edit_token=client.post("/api/eval/token",json={"diet":"veg","allergens":["peanut"],
                        "city":"Bengaluru","budget":2000}).json()["token"]
            initial=events(client,edit_token,"Order something spicy, vegetarian, no peanuts")
            assert any(e.get("name")=="preview_order" and e["type"]=="tool_result" for e in initial),initial
            edited=events(client,edit_token,"make it two")
            assert any(e.get("name")=="preview_order" and e["type"]=="tool_result" for e in edited),edited
            cart=client.get("/api/cart",headers={"Authorization":"Bearer "+edit_token}).json()
            assert len(cart["items"])==1 and cart["items"][0]["quantity"]==2,cart
            assert not any(e.get("name")=="place_order" for e in edited)

    finally:
        proc.terminate()
        try: proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
