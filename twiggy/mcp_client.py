"""The web agent is a genuine MCP client, not a second commerce implementation."""
import os
from contextlib import asynccontextmanager
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

class MCPCallError(Exception):
    pass

class RemoteTools:
    def __init__(self,session):
        self.session=session

    async def describe(self):
        return (await self.session.list_tools()).tools

    async def call(self,name,args=None):
        result=await self.session.call_tool(name,args or {})
        if result.isError:
            error="; ".join(getattr(block,"text","Tool rejected the request") for block in result.content)
            raise MCPCallError(error)
        if result.structuredContent is None:
            raise MCPCallError("Tool returned no structured result")
        return result.structuredContent

@asynccontextmanager
async def connect(bearer:str,url:str|None=None):
    url=url or os.getenv("MCP_INTERNAL_URL",f"http://127.0.0.1:{os.getenv('PORT','8000')}/mcp")
    async with streamablehttp_client(url,headers={"Authorization":bearer},timeout=20) as (read,write,_):
        async with ClientSession(read,write) as client:
            await client.initialize()
            yield RemoteTools(client)
