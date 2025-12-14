import asyncio
import random
from typing import List
from uuid import uuid4

from scipy import stats
from sqlalchemy.orm import Session

from ..core.models import ImprovementCycle, Query
from ..core.orchestrator import ParallelQueryOrchestrator
from ..improvement.analyzer import TestSuite


class ImprovementReport:
    def __init__(
        self,
        old_version: int,
        new_version: int,
        old_accuracy: float,
        new_accuracy: float,
        accuracy_delta: float,
        p_value: float,
        effect_size: float,
        is_significant: bool,
        recommendation: str
    ):
        self.old_version = old_version
        self.new_version = new_version
        self.old_accuracy = old_accuracy
        self.new_accuracy = new_accuracy
        self.accuracy_delta = accuracy_delta
        self.p_value = p_value
        self.effect_size = effect_size
        self.is_significant = is_significant
        self.recommendation = recommendation


class ImprovementValidator:
    """
    A/B test old vs new strategy on held-out test suite.
    Require statistical significance for adoption.
    """

    def __init__(self, db_session: Session):
        self.db = db_session

    async def validate_improvement(
        self,
        old_strategy_version: int,
        new_strategy_version: int,
        test_suite: TestSuite,
        old_orchestrator: ParallelQueryOrchestrator,
        new_orchestrator: ParallelQueryOrchestrator
    ) -> ImprovementReport:
        """
        Process:
        1. Split test suite 50/50 randomly
        2. Run old strategy on split A
        3. Run new strategy on split B
        4. Measure: accuracy, latency, cost
        5. Statistical test: t-test for accuracy difference
        6. Require: p < 0.05, effect size > 0.1 (10% improvement)
        """

        # Split test suite
        split_a, split_b = self._split_test_suite(test_suite, ratio=0.5)

        # Run in parallel
        old_results, new_results = await asyncio.gather(
            self._run_batch(old_orchestrator, split_a),
            self._run_batch(new_orchestrator, split_b)
        )

        # Compute metrics
        old_accuracy = self._compute_accuracy(old_results)
        new_accuracy = self._compute_accuracy(new_results)

        # Statistical test
        if old_results and new_results:
            t_stat, p_value = stats.ttest_ind(old_results, new_results, equal_var=False)
        else:
            p_value = 1.0

        accuracy_delta = new_accuracy - old_accuracy
        effect_size = accuracy_delta / old_accuracy if old_accuracy > 0 else 0

        # Decision
        is_improvement = (p_value < 0.05) and (effect_size > 0.1)

        report = ImprovementReport(
            old_version=old_strategy_version,
            new_version=new_strategy_version,
            old_accuracy=old_accuracy,
            new_accuracy=new_accuracy,
            accuracy_delta=accuracy_delta,
            p_value=p_value,
            effect_size=effect_size,
            is_significant=is_improvement,
            recommendation="ADOPT" if is_improvement else "REJECT"
        )

        # Save to database
        self._save_report_to_db(report)

        return report

    def _split_test_suite(self, test_suite: TestSuite, ratio: float) -> Tuple[List[Query], List[Query]]:
        """Split test suite randomly."""
        all_tests = []
        for pattern in test_suite.patterns:
            all_tests.extend([test.query for test in pattern["tests"]])

        random.shuffle(all_tests)
        split_point = int(len(all_tests) * ratio)
        return all_tests[:split_point], all_tests[split_point:]

    async def _run_batch(
        self,
        orchestrator: ParallelQueryOrchestrator,
        queries: List[Query]
    ) -> List[float]:
        """Execute queries and collect accuracy scores"""
        results = []
        for query in queries:
            try:
                synthesis, trace = await orchestrator.process_query(query)
                # Use confidence as accuracy proxy
                accuracy_score = synthesis.confidence if synthesis.success else 0.0
                results.append(accuracy_score)
            except Exception as e:
                # On failure, score as 0
                results.append(0.0)

        return results

    def _compute_accuracy(self, results: List[float]) -> float:
        """Compute average accuracy."""
        return sum(results) / len(results) if results else 0.0

    def _save_report_to_db(self, report: ImprovementReport):
        """Save improvement report to SQLite improvement_cycles table."""
        improvement_cycle = ImprovementCycle(
            cycle_id=uuid4(),
            strategy_version=report.new_version,
            failed_traces=[],  # Not applicable for validation
            test_suite=[],     # Not applicable for validation
            edits_applied=[],  # Not applicable for validation
            accuracy_before=report.old_accuracy,
            accuracy_after=report.new_accuracy,
            statistical_significance=report.is_significant
        )

        self.db.add(improvement_cycle)
        self.db.commit()