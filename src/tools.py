"""
Tool-calling scaffold. Add your own tools here: one entry in TOOL_SPECS
(OpenAI function-calling schema) plus a branch in dispatch_tool. The `echo`
tool is a placeholder showing the shape — delete it once you've added a
real one.
"""

TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "echo",
            "description": "Echo a string back. Placeholder — replace with real tools.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
]


def dispatch_tool(secrets, name, arguments):
    if name == "echo":
        return {"echo": arguments.get("text", "")}
    return {"error": f"unknown tool {name}"}
