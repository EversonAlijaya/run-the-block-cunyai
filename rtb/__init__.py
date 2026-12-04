"""Run the Block: risk model, safe loop routing and the AI layer.

The app only needs one call:

    from rtb import plan
    result = plan("3 mile loop from BMCC tonight")

See docs/routing-and-ai.md for what `result` contains.
"""


def plan(*args, **kwargs):
    from rtb.planner import plan as _plan  # imported on first use so `import rtb` stays fast
    return _plan(*args, **kwargs)


__all__ = ["plan"]
