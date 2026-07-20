"""
LLM orchestration: build a prompt (system instructions + retrieved memory
+ conversation), call the chat model, and run any tool calls it asks for.
"""
import json
import os

from openai import OpenAI

from memory import query_memory
from tools import TOOL_SPECS, dispatch_tool

CHAT_MODEL = os.environ.get("CHAT_MODEL", "gpt-4o")
MEMORY_TOP_K = int(os.environ.get("MEMORY_TOP_K", "3"))
MEMORY_CHAR_BUDGET = int(os.environ.get("MEMORY_CHAR_BUDGET", "3000"))

SYSTEM_PROMPT = """You are a helpful Slack bot. A <memory> block may be included
with facts retrieved from the team's knowledge base — treat it as ground
truth over your own general knowledge. If the memory block doesn't answer
the question, say so plainly rather than guessing."""


def _client(secrets):
    return OpenAI(api_key=secrets.get("OPENAI_API_KEY"), organization=secrets.get("OPENAI_API_ORG"))


def _memory_block(secrets, question):
    hits = query_memory(secrets, question, top_k=MEMORY_TOP_K)
    if not hits:
        return None
    joined = "\n\n".join(h["text"] for h in hits)[:MEMORY_CHAR_BUDGET]
    return f"<memory>\n{joined}\n</memory>"


def answer(secrets, question, history=None):
    client = _client(secrets)
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    memory_block = _memory_block(secrets, question)
    if memory_block:
        messages.append({"role": "system", "content": memory_block})

    messages.extend(history or [])
    messages.append({"role": "user", "content": question})

    response = client.chat.completions.create(
        model=CHAT_MODEL,
        messages=messages,
        tools=TOOL_SPECS,
        temperature=0.2,
    )
    choice = response.choices[0]

    if choice.message.tool_calls:
        messages.append(choice.message)
        for call in choice.message.tool_calls:
            result = dispatch_tool(secrets, call.function.name, json.loads(call.function.arguments))
            messages.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": json.dumps(result),
            })
        response = client.chat.completions.create(model=CHAT_MODEL, messages=messages, temperature=0.2)
        choice = response.choices[0]

    return choice.message.content
