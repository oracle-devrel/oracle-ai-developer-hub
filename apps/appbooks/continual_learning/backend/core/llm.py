"""The model: xAI Grok on OCI Generative AI, reached through its OpenAI-compatible endpoint."""
from __future__ import annotations

import inspect
import itertools
import json
import os
import time
import typing

from openai import APIConnectionError, APITimeoutError, InternalServerError, OpenAI, RateLimitError

MODEL = os.getenv("OAMP_LLM", "openai/xai.grok-4.3").split("/", 1)[-1]


def oci_clients() -> list[OpenAI]:
    """One client per key: the keys for the main region first, then the keys for the fallback region."""
    found = []
    for endpoint, name in [
        ("OCI_GENAI_ENDPOINT", "OCI_GENAI_API_KEY"),
        ("OCI_GENAI_FALLBACK_ENDPOINT", "OCI_GENAI_FALLBACK_API_KEY"),
    ]:
        for suffix in ("", "_2", "_3", "_4"):
            if os.getenv(endpoint) and os.getenv(name + suffix):
                found.append(
                    OpenAI(
                        base_url=os.environ[endpoint],
                        api_key=os.environ[name + suffix],
                        timeout=120,
                        max_retries=0,
                    )
                )
    if not found:
        raise RuntimeError(
            "Set OCI_GENAI_ENDPOINT and OCI_GENAI_API_KEY in .env (see .env.example)."
        )
    return found


CLIENTS: list[OpenAI] = []
MODEL_CALLS: list[dict] = []  # every call this process made: who asked, tokens, seconds
_turn = itertools.count()
BUSY = (RateLimitError, APIConnectionError, APITimeoutError, InternalServerError)


def chat(messages: list[dict], purpose: str = "agent", **options):
    """One model call. Calls take turns across the keys, and a busy key hands over to the next one."""
    if not CLIENTS:
        CLIENTS.extend(oci_clients())
    for attempt in range(2 * len(CLIENTS)):
        client = CLIENTS[next(_turn) % len(CLIENTS)]
        started = time.time()
        try:
            reply = client.chat.completions.create(model=MODEL, messages=messages, **options)
        except BUSY:
            if attempt == 2 * len(CLIENTS) - 1:
                raise
            time.sleep(min(2**attempt, 8))
            continue
        MODEL_CALLS.append(
            {
                "purpose": purpose,
                "prompt_tokens": reply.usage.prompt_tokens,
                "completion_tokens": reply.usage.completion_tokens,
                "seconds": round(time.time() - started, 2),
            }
        )
        return reply


def fields(**properties) -> dict:
    """A JSON object in which every field is required and nothing else is allowed."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


TEXT = {"type": "string"}


def listed(item: dict) -> dict:
    return {"type": "array", "items": item}


def ask_json(instruction: str, material: str, answer: dict, purpose: str) -> dict:
    """Ask the model for an answer in a fixed shape. The model proposes; the caller's code decides."""
    reply = chat(
        [{"role": "system", "content": instruction}, {"role": "user", "content": material}],
        purpose=purpose,
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "answer", "strict": True, "schema": answer},
        },
    )
    return json.loads(reply.choices[0].message.content)


def spent(since: int = 0, purpose: str | None = None) -> dict:
    """Tokens and seconds of the model calls made since a position in MODEL_CALLS."""
    calls = [c for c in MODEL_CALLS[since:] if purpose is None or c["purpose"] == purpose]
    return {
        "calls": len(calls),
        "tokens": sum(c["prompt_tokens"] + c["completion_tokens"] for c in calls),
        "seconds": round(sum(c["seconds"] for c in calls), 1),
    }


JSON_TYPE = {str: "string", float: "number", int: "integer", bool: "boolean"}


def tool_schema(function, notes: list[str] = ()) -> dict:
    """A Python function as the model sees it: its name, its docstring, its arguments, and what use has taught."""
    hints = typing.get_type_hints(function)
    arguments = {
        name: {"type": JSON_TYPE[hints[name]]} for name in inspect.signature(function).parameters
    }
    description = function.__doc__ + (
        "\nLearned from use:\n" + "\n".join(f"- {n}" for n in notes) if notes else ""
    )
    return {
        "type": "function",
        "function": {
            "name": function.__name__,
            "description": description,
            "parameters": fields(**arguments),
        },
    }
