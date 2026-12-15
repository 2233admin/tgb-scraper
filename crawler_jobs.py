"""Checkout job registry used by existing crawler and scheduler calls."""
from pathlib import Path
from nmd_runtime.crawler_jobs import DEFAULT_TIMEOUT, Job
from nmd_runtime import crawler_jobs as registry

CONFIG = Path(__file__).resolve().with_name('crawlers.json')


def load_jobs(path=CONFIG):
    return registry.load_jobs(path)


def write_jobs(jobs, path=CONFIG):
    return registry.write_jobs(jobs, path)
