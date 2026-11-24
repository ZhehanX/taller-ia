"""Server-sent event frames for the wizard (plan T6).

Frame types: `observability`, `tool_event`, `queue` (waiting for a model
slot, T21), `error`, plus the OpenAI-style content chunks relayed from LAMB.

The observability frame is the trace (assembler.Trace.to_dict): the payload
exactly as sent to LAMB as `request_body`, and the segments as slices of its
messages, with the budget and the retrieval. The panel never reconstructs
the request. The old branch's copies of the same text (system_instructions,
user_input, rag_context, retrieved_sources, final_llm_messages) are gone, and
the "result" frame only adds what the answer told (who answered, why it
ended) to the last "request" frame, which the SPA already has (X20: a turn's
stream carried an 83 KB document six times)."""

import json

from .assembler import Trace


def observability(trace: Trace, phase: str, rag_mode: str) -> dict:
    """phase: "preview" (steps 1-4, nothing sent), "request" (sent before
    calling LAMB, so the panel shows the input while the model thinks) or
    "result" (after the answer: the model LAMB reported and why the answer
    ended; the request is the last "request" frame's)."""
    if phase == "result":
        return {"type": "observability", "data": {
            "phase": phase, "rag_mode": rag_mode, "model": trace.model,
            "finish_reason": trace.finish_reason}}
    data = trace.to_dict()
    return {"type": "observability",
            "data": {"phase": phase, "rag_mode": rag_mode, "request_body": data.pop("payload"),
                     **data}}


def error(message: str, kind: str = "internal_error", hint: str = "", hint_code: str = "",
          **values) -> dict:
    """`type` and `hint_code` are what the SPA translates (X26); `values`
    fill its text (a limit, a number of tokens)."""
    return {"type": "error", "data": {"message": message, "type": kind, "hint": hint,
                                      "hint_code": hint_code, **values}}


def sse(frame: dict) -> str:
    return f"data: {json.dumps(frame, ensure_ascii=False)}\n\n"
