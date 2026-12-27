"""Demo real MCP Streamable HTTP client connecting to /mcp with a per-user Bearer token."""
import asyncio
import json
import os
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


BASE_URL = os.getenv("TWIGGY_URL", "http://127.0.0.1:8000")


async def main():
    async with httpx.AsyncClient() as http:
        tok = await http.post(
            f"{BASE_URL}/api/eval/token",
            json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        )
        tok.raise_for_status()
        bearer = tok.json()["token"]
        print("Obtained eval token for Bengaluru veg (no peanut) user.")

    headers = {"Authorization": f"Bearer {bearer}"}
    async with httpx.AsyncClient(headers=headers) as http_client:
        async with streamable_http_client(f"{BASE_URL}/mcp", http_client=http_client) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools = await session.list_tools()
                print("Connected to /mcp! Tools:", [t.name for t in tools.tools])

                res = await session.call_tool("search_restaurants", {"city": "Bengaluru", "limit": 3})
                print("search_restaurants:", res.content[0].text[:250], "...")


if __name__ == "__main__":
    asyncio.run(main())
