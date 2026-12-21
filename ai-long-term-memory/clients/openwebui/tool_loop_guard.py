"""
title: Tool loop guard
author: memgw
description: Makes the model answer when the same tool call keeps returning the same result, and caps tool rounds per reply.
version: 1.0
"""
import collections
from pydantic import BaseModel

STOP = ('Tool use has stopped for this response because the same call kept returning the same result. Use the results and context '
        'already available to answer the user. Do not request or describe additional tool calls.')


class Filter:
    class Valves(BaseModel):
        priority: int = 50
        max_rounds: int = 40
        max_repeats: int = 3

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body, __request__=None):
        # Open WebUI reads this per-request value before its tool loop (its own default is 1024); subagents set their own.
        if __request__ is not None and not hasattr(__request__.state, 'max_tool_call_iterations'):
            __request__.state.max_tool_call_iterations = self.valves.max_rounds
        return body

    async def request(self, body):
        """Runs before every model call. Open WebUI's own check only sees one call failing twice in a row, not A, B, A, B with empty results."""
        try:
            msgs = body.get('messages') or []
            start = max((i for i, m in enumerate(msgs) if m.get('role') == 'user'), default=-1) + 1   # this turn only
            results = {m.get('tool_call_id'): str(m.get('content')) for m in msgs[start:] if m.get('role') == 'tool'}
            seen = collections.Counter()
            for m in msgs[start:]:
                for c in m.get('tool_calls') or []:
                    if c.get('id') in results:      # result is part of the key, so polling that makes progress is not a loop
                        f = c.get('function') or {}
                        seen[(f.get('name'), str(f.get('arguments')), results[c['id']])] += 1
            if seen and max(seen.values()) >= self.valves.max_repeats:
                return {**body, 'tool_choice': 'none', 'messages': [*msgs, {'role': 'user', 'content': STOP}]}
        except Exception:
            pass
        return body
