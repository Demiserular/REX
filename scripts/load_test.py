"""Locust load-testing entrypoint for the REX API."""

import random
from locust import HttpUser, between, task

EXAMPLE_QUERIES = [
    "Solve this ARC pattern: [[0, 1], [1, 0]]",
    "Predict the next color mapping in this grid",
    "Determine the rotation needed for the target pattern",
]


class RecursionUser(HttpUser):
    wait_time = between(1, 3)

    @task
    def query_api(self):
        payload = {
            "query": random.choice(EXAMPLE_QUERIES),
            "models": ["gpt-4", "claude-3.5-sonnet"],
            "metadata": {"source": "locust"},
        }
        self.client.post("/run", json=payload)


# Run with:
# locust -f scripts/load_test.py --host=http://localhost:8000
