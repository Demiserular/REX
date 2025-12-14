from collections import defaultdict
from datetime import datetime
from typing import Dict, List
from uuid import uuid4

import chromadb
from chromadb import Client
from sentence_transformers import SentenceTransformer
from sklearn.cluster import KMeans
from sqlalchemy.orm import Session

from ..core.executor import AsyncModelExecutor
from ..core.models import ExecutionTrace, Query


class FailureReport:
    def __init__(self, total_failures: int, failure_rate: float, patterns: List['Pattern'],
                 worst_categories: List[Dict], model_performance: Dict):
        self.total_failures = total_failures
        self.failure_rate = failure_rate
        self.patterns = patterns
        self.worst_categories = worst_categories
        self.model_performance = model_performance


class Pattern:
    def __init__(self, description: str, examples: List[str], frequency: int, category: str = None):
        self.description = description
        self.examples = examples
        self.frequency = frequency
        self.category = category


class TestSuite:
    def __init__(self, patterns: List[Dict]):
        self.patterns = patterns

    def add_pattern_tests(self, pattern: Pattern, tests: List['LabeledQuery']):
        self.patterns.append({
            "pattern": pattern,
            "tests": tests
        })


class LabeledQuery:
    def __init__(self, query: Query, label: str, difficulty: str):
        self.query = query
        self.label = label
        self.difficulty = difficulty


class SyntheticTestGenerator:
    """
    Generate variations of failed queries for held-out testing.

    Example: If "90° rotation + color inversion" pattern failed,
    generate similar tasks: "180° rotation + color swap", "reflection + color inversion"
    """

    def __init__(self, executor: AsyncModelExecutor, vector_store: SentenceTransformer):
        self.executor = executor
        self.vector_store = vector_store

    async def generate_test_suite(
        self,
        failure_report: FailureReport,
        tests_per_pattern: int = 10
    ) -> TestSuite:
        """
        For each failure pattern:
        1. Extract core characteristics
        2. Prompt LLM to generate N similar but distinct tasks
        3. Ensure diversity (embedding similarity < 0.85 within suite)
        4. Label with expected difficulty
        """

        test_suite = TestSuite([])

        for pattern in failure_report.patterns:
            # Generate variations
            variations = await self._generate_variations(pattern, tests_per_pattern)

            # Ensure diversity
            diverse_variations = await self._ensure_diversity(variations)

            # Add ground truth (if available) or mark for manual labeling
            labeled_tests = await self._add_labels(diverse_variations)

            test_suite.add_pattern_tests(pattern, labeled_tests)

        return test_suite

    async def _generate_variations(
        self,
        pattern: Pattern,
        count: int
    ) -> List[Query]:
        """
        Prompt: "Generate {count} queries similar to this failed pattern:
        Pattern: {pattern.description}
        Example failures: {pattern.example_queries}

        Requirements:
        - Same category (spatial/color/logic/pattern)
        - Similar complexity
        - Distinct enough to be meaningful tests
        "
        """
        prompt = f"""Generate {count} queries similar to this failed pattern:
Pattern: {pattern.description}
Example failures: {', '.join(pattern.examples)}

Requirements:
- Same category ({pattern.category})
- Similar complexity
- Distinct enough to be meaningful tests
- Output as JSON list of strings

Output format: ["query1", "query2", ...]"""

        response = await self.executor.query_single_model(prompt, "gpt-4", uuid4())

        try:
            import json
            query_texts = json.loads(response.response_text)
            queries = [
                Query(id=uuid4(), text=text, timestamp=datetime.now())
                for text in query_texts
            ]
            return queries
        except (json.JSONDecodeError, KeyError):
            # Fallback: return empty list or simple variations
            return []

    async def _ensure_diversity(self, queries: List[Query]) -> List[Query]:
        """
        Validate diversity with embeddings (similarity < 0.85).
        Remove overly similar queries.
        """
        if len(queries) <= 1:
            return queries

        texts = [q.text for q in queries]
        embeddings = self.vector_store.encode(texts)

        from sklearn.metrics.pairwise import cosine_similarity
        sim_matrix = cosine_similarity(embeddings)

        # Keep queries that aren't too similar to others
        diverse_indices = []
        for i in range(len(queries)):
            max_sim = max(sim_matrix[i][j] for j in range(len(queries)) if j != i)
            if max_sim < 0.85:  # Threshold for diversity
                diverse_indices.append(i)

        return [queries[i] for i in diverse_indices]

    async def _add_labels(self, queries: List[Query]) -> List[LabeledQuery]:
        """
        For ARC tasks, load ground truth from dataset.
        For synthetic tasks, use model consensus or manual annotation.
        """
        labeled_tests = []

        for query in queries:
            # For synthetic tasks, use simple labeling
            # In a real implementation, this could involve:
            # - Checking against ARC dataset
            # - Using model consensus for expected answers
            # - Manual annotation workflow

            # Simple heuristic based on query complexity
            difficulty = "easy" if len(query.text.split()) < 10 else "medium"

            labeled_test = LabeledQuery(
                query=query,
                label="synthetic",  # Could be "arc_task" if matched to dataset
                difficulty=difficulty
            )
            labeled_tests.append(labeled_test)

        return labeled_tests


class ExecutionTraceAnalyzer:
    """
    Analyzes failed queries to find systematic issues:
    - Which decomposition strategies fail?
    - Which model combinations struggle?
    - Which task categories have low accuracy?
    """

    def __init__(self, db_session: Session, vector_store: SentenceTransformer, executor: AsyncModelExecutor = None):
        self.db = db_session
        self.vector_store = vector_store
        self.executor = executor
        self.chroma_client = Client()
        self.test_generator = SyntheticTestGenerator(executor, vector_store) if executor else None

    async def analyze_failures(
        self,
        min_traces: int = 50
    ) -> FailureReport:
        """
        Query SQLite for recent traces where success=False.
        Cluster failures by:
        1. Task category (spatial, color, logic, pattern)
        2. Decomposition strategy used
        3. Model ensemble configuration
        4. Failure symptoms (low confidence, wrong answer, timeout)
        """

        # Get failed traces
        failed_traces = self.db.query(ExecutionTrace)\
            .filter(ExecutionTrace.success == False)\
            .order_by(ExecutionTrace.query.timestamp.desc())\
            .limit(100)\
            .all()

        if len(failed_traces) < min_traces:
            return FailureReport(0, 0.0, [], [], {})

        # Get total traces for failure rate
        total_traces = self.db.query(ExecutionTrace).count()
        failure_rate = len(failed_traces) / total_traces if total_traces > 0 else 0

        # Cluster by failure type using embeddings
        failure_clusters = await self._cluster_failures(failed_traces)

        # Identify common patterns
        patterns = []
        for cluster in failure_clusters:
            if cluster:  # Skip empty clusters
                pattern = await self._extract_pattern(cluster)
                patterns.append(pattern)

        # Statistical analysis
        stats = self._compute_statistics(failed_traces)

        return FailureReport(
            total_failures=len(failed_traces),
            failure_rate=failure_rate,
            patterns=patterns,
            worst_categories=stats["worst_categories"],
            model_performance=stats["model_performance"]
        )

    async def _cluster_failures(
        self,
        traces: List[ExecutionTrace]
    ) -> List[List[ExecutionTrace]]:
        """
        Use ChromaDB embeddings + K-means clustering:
        1. Embed query text for each trace
        2. Cluster similar failures
        3. Label clusters (e.g., "rotation pattern failures")
        """
        if len(traces) < 2:
            return [traces]

        texts = [t.query.text for t in traces]
        embeddings = self.vector_store.encode(texts)

        # Use K-means for clustering
        n_clusters = min(5, len(traces))
        kmeans = KMeans(n_clusters=n_clusters, random_state=42, n_init=10)
        labels = kmeans.fit_predict(embeddings)

        # Group traces by cluster
        clusters = [[] for _ in range(n_clusters)]
        for i, label in enumerate(labels):
            clusters[label].append(traces[i])

        return clusters

    async def _extract_pattern(self, cluster: List[ExecutionTrace]) -> Pattern:
        """
        For a cluster, identify:
        - Common query characteristics
        - Shared decomposition mistakes
        - Consistent model disagreements

        Use LLM to summarize: "These failures occur when..."
        """
        if not cluster:
            return Pattern("Empty cluster", [], 0)

        # Extract common characteristics
        categories = defaultdict(int)
        for trace in cluster:
            for sq in trace.sub_queries:
                categories[sq.category] += 1

        most_common_category = max(categories.items(), key=lambda x: x[1])[0] if categories else "unknown"

        # Simple pattern extraction (could be enhanced with LLM)
        description = f"Failures in {most_common_category} category with {len(cluster)} occurrences"

        examples = [t.query.text for t in cluster[:3]]  # First 3 examples

        return Pattern(
            description=description,
            examples=examples,
            frequency=len(cluster),
            category=most_common_category
        )

    def _compute_statistics(self, traces: List[ExecutionTrace]) -> Dict:
        """
        Aggregate metrics:
        - Failure rate by category
        - Average confidence on failures vs successes
        - Model accuracy rankings
        - Decomposition strategy success rates
        """
        # Category analysis
        category_stats = defaultdict(lambda: {"failures": 0})
        for trace in traces:
            for sq in trace.sub_queries:
                category_stats[sq.category]["failures"] += 1

        # Get total traces per category (approximate from recent traces)
        all_recent_traces = self.db.query(ExecutionTrace)\
            .order_by(ExecutionTrace.query.timestamp.desc())\
            .limit(500)\
            .all()

        for trace in all_recent_traces:
            for sq in trace.sub_queries:
                if sq.category in category_stats:
                    category_stats[sq.category]["total"] = category_stats[sq.category].get("total", 0) + 1

        worst_categories = []
        for cat, stats in category_stats.items():
            total = stats.get("total", 0)
            failures = stats["failures"]
            if total > 0:
                failure_rate = failures / total
                worst_categories.append({
                    "category": cat,
                    "failure_rate": failure_rate,
                    "total_traces": total
                })

        worst_categories.sort(key=lambda x: x["failure_rate"], reverse=True)

        # Model performance
        model_stats = defaultdict(lambda: {"failures": 0, "total": 0})
        for trace in traces:
            for response in trace.responses:
                model_stats[response.model_name]["failures"] += 1

        for trace in all_recent_traces:
            for response in trace.responses:
                model_stats[response.model_name]["total"] += 1

        model_performance = {}
        for model, stats in model_stats.items():
            total = stats["total"]
            failures = stats["failures"]
            if total > 0:
                accuracy = 1 - (failures / total)
                model_performance[model] = {
                    "accuracy": accuracy,
                    "total_queries": total
                }

        return {
            "worst_categories": worst_categories[:5],  # Top 5
            "model_performance": model_performance
        }