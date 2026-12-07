"""Bounded parallel execution for independent experiments."""

from concurrent.futures import ThreadPoolExecutor


def collect(items, evaluate, jobs):
    if type(jobs) is not int or not 1 <= jobs <= 32:
        raise ValueError("jobs must be an integer from 1 to 32")
    if jobs == 1 or len(items) <= 1:
        return {key: evaluate(value) for key, value in items.items()}
    with ThreadPoolExecutor(max_workers=min(jobs, len(items))) as pool:
        return dict(zip(items, pool.map(evaluate, items.values()), strict=True))
