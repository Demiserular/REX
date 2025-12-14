import json
from typing import List
from uuid import uuid4

import chromadb
from chromadb import Client

from ..core.executor import AsyncModelExecutor
from ..core.models import Query, SubQuery


class QueryDecomposer:
    """
    Uses LLM to decompose queries using tree-of-thought pattern.
    Example: "Solve this ARC pattern puzzle" →
      - "Identify spatial transformations (rotation, reflection)"
      - "Analyze color mapping patterns"
      - "Check for symmetry rules"
      - "Detect cell adjacency logic"
    """

    def __init__(self, executor: AsyncModelExecutor):
        self.executor = executor
        self.chroma_client = Client()
        self.decomposition_prompt = """
        You are a meta-cognitive planner. Break this complex query into 3-6 independent sub-queries that:
        1. Can be answered in isolation
        2. Together solve the original query
        3. Are categorized by type: spatial, color, logic, pattern, retrieval

        Query: {query}

        Output JSON format:
        {{
          "sub_queries": [
            {{"text": "...", "category": "spatial", "priority": 1}},
            ...
          ],
          "decomposition_strategy": "divide-and-conquer | multi-perspective | layered-reasoning"
        }}
        """

    async def decompose(self, query: Query) -> List[SubQuery]:
        """
        Steps:
        1. Query GPT-4 with decomposition prompt
        2. Parse JSON response
        3. Validate sub-queries are independent (use embedding similarity check)
        4. Assign priorities (critical path first)
        5. Return SubQuery objects
        """
        for attempt in range(3):  # Retry up to 3 times if validation fails
            try:
                response = await self.executor.query_single_model(
                    self.decomposition_prompt.format(query=query.text),
                    "gpt-4",
                    query.id
                )

                data = json.loads(response.response_text)
                sub_queries_data = data["sub_queries"]

                sub_queries = []
                for sq_data in sub_queries_data:
                    sq = SubQuery(
                        id=uuid4(),
                        parent_id=query.id,
                        text=sq_data["text"],
                        category=sq_data["category"],
                        priority=sq_data.get("priority", 1)
                    )
                    sub_queries.append(sq)

                if await self.validate_independence(sub_queries):
                    return sub_queries
                else:
                    continue  # Retry

            except (json.JSONDecodeError, KeyError, ValueError) as e:
                continue  # Retry on parsing errors

        # If all retries fail, return empty list or raise error
        raise ValueError("Failed to decompose query after retries")

    async def validate_independence(self, sub_queries: List[SubQuery]) -> bool:
        """
        Check sub-queries aren't overly redundant using:
        - Cosine similarity of embeddings (threshold: 0.7)
        - Ensure different categories represented
        """
        if len(sub_queries) < 2:
            return True

        # Check category diversity
        categories = set(sq.category for sq in sub_queries)
        if len(categories) < len(sub_queries) * 0.5:  # At least 50% unique categories
            return False

        # Check embedding similarity
        collection = self.chroma_client.get_or_create_collection("temp_validation")
        ids = [str(uuid4()) for _ in sub_queries]
        texts = [sq.text for sq in sub_queries]

        try:
            collection.add(ids=ids, documents=texts)

            for i, sq_id in enumerate(ids):
                results = collection.query(
                    query_texts=[sub_queries[i].text],
                    n_results=2  # Get itself and closest other
                )
                distances = results['distances'][0]
                if len(distances) > 1 and distances[1] < 0.3:  # Cosine distance < 0.3 means similarity > 0.7
                    return False

            return True

        finally:
            # Clean up temporary collection
            try:
                self.chroma_client.delete_collection("temp_validation")
            except:
                pass