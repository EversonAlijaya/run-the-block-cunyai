"""Build guide Step 23: "Why this route".

    from ai.explain import explain_route
    text, written_by = explain_route(route_summary(...))
Uses only the facts given and says "fewer reported crashes", never "safe". If Gemini (or the
Claude backup) fails, a template sentence is built from the same facts.
"""

from rtb.ai import explain_route

__all__ = ["explain_route"]
