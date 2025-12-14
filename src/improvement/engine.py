import asyncio
import time
from typing import Dict, Any, Optional
from uuid import uuid4

from tqdm.asyncio import tqdm

from ..core.models import ImprovementCycle
from ..improvement.analyzer import ExecutionTraceAnalyzer, SyntheticTestGenerator
from ..improvement.editor import StrategyEditor
from ..improvement.validator import ImprovementValidator


class SelfImprovementEngine:
    """
    Complete self-improvement loop:
    Failures → Analyze → Generate Tests → Edit Strategy → Validate → Adopt/Reject
    """

    def __init__(
        self,
        analyzer: ExecutionTraceAnalyzer,
        test_generator: SyntheticTestGenerator,
        editor: StrategyEditor,
        validator: ImprovementValidator,
        db_session,
        websocket=None
    ):
        self.analyzer = analyzer
        self.test_gen = test_generator
        self.editor = editor
        self.validator = validator
        self.db = db_session
        self.websocket = websocket

    async def run_improvement_cycle(self) -> Dict[str, Any]:
        """
        Full cycle (target: <5min):
        """
        cycle_start = time.time()

        await self._emit_event("cycle_started", {"timestamp": time.time()})

        # Step 1: Analyze recent failures
        print("📊 Analyzing execution traces...")
        await self._emit_event("analyzing_traces", {"step": 1, "total": 6})

        failure_report = await self.analyzer.analyze_failures(min_traces=50)

        if failure_report.total_failures < 10:
            await self._emit_event("cycle_completed", {
                "status": "SKIPPED",
                "reason": "Insufficient failures",
                "cycle_time": time.time() - cycle_start
            })
            return {
                "status": "SKIPPED",
                "reason": "Insufficient failures",
                "cycle_time": time.time() - cycle_start
            }

        # Step 2: Generate test suite
        print("🧪 Generating synthetic tests...")
        await self._emit_event("generating_tests", {"step": 2, "total": 6})

        test_suite = await self.test_gen.generate_test_suite(
            failure_report, tests_per_pattern=10
        )

        # Step 3: Propose edits
        print("✏️  Proposing strategy edits...")
        await self._emit_event("proposing_edits", {"step": 3, "total": 6})

        proposed_edits = await self.editor.propose_edits(failure_report)

        if not proposed_edits:
            await self._emit_event("cycle_completed", {
                "status": "NO_EDITS",
                "reason": "No improvements proposed",
                "cycle_time": time.time() - cycle_start
            })
            return {
                "status": "NO_EDITS",
                "reason": "No improvements proposed",
                "cycle_time": time.time() - cycle_start
            }

        # Step 4: Apply edits
        print("🔧 Applying edits...")
        await self._emit_event("applying_edits", {"step": 4, "total": 6})

        new_version = self.editor.apply_edits(proposed_edits)

        # Step 5: Validate
        print("🧪 Running A/B validation...")
        await self._emit_event("running_validation", {"step": 5, "total": 6})

        # Note: Need to load old and new orchestrators for validation
        # This assumes the validator handles loading different versions
        improvement_report = await self.validator.validate_improvement(
            old_strategy_version=new_version - 1,
            new_strategy_version=new_version,
            test_suite=test_suite,
            old_orchestrator=None,  # Would need to be passed or loaded
            new_orchestrator=None   # Would need to be passed or loaded
        )

        # Step 6: Adopt or rollback
        if improvement_report.is_significant:
            print(f"✅ Improvement validated! Accuracy: {improvement_report.old_accuracy:.1%} → {improvement_report.new_accuracy:.1%}")
            status = "ADOPTED"
            await self._emit_event("improvement_adopted", {
                "old_accuracy": improvement_report.old_accuracy,
                "new_accuracy": improvement_report.new_accuracy,
                "improvement": improvement_report.accuracy_delta
            })
        else:
            print("❌ No significant improvement. Rolling back.")
            self.editor.rollback(new_version)
            status = "REJECTED"
            await self._emit_event("improvement_rejected", {
                "reason": "No significant improvement",
                "p_value": improvement_report.p_value,
                "effect_size": improvement_report.effect_size
            })

        cycle_time = time.time() - cycle_start

        # Save cycle to database
        cycle = ImprovementCycle(
            cycle_id=uuid4(),
            strategy_version=new_version if status == "ADOPTED" else new_version - 1,
            failed_traces=[],  # Could store failure trace IDs
            test_suite=[],     # Could store test query IDs
            edits_applied=[],  # Could store edit descriptions
            accuracy_before=improvement_report.old_accuracy,
            accuracy_after=improvement_report.new_accuracy,
            statistical_significance=improvement_report.is_significant
        )

        self.db.add(cycle)
        self.db.commit()

        result = {
            "status": status,
            "cycle_id": str(cycle.cycle_id),
            "strategy_version": cycle.strategy_version,
            "old_accuracy": improvement_report.old_accuracy,
            "new_accuracy": improvement_report.new_accuracy,
            "accuracy_delta": improvement_report.accuracy_delta,
            "p_value": improvement_report.p_value,
            "effect_size": improvement_report.effect_size,
            "cycle_time": cycle_time,
            "failure_report": {
                "total_failures": failure_report.total_failures,
                "failure_rate": failure_report.failure_rate,
                "patterns_found": len(failure_report.patterns)
            },
            "edits_applied": len(proposed_edits)
        }

        await self._emit_event("cycle_completed", result)
        return result

    async def run_continuous_improvement(self, interval_hours: int = 24):
        """Background task: Run improvement cycle periodically"""
        print(f"🚀 Starting continuous improvement (every {interval_hours} hours)")

        while True:
            try:
                cycle_result = await self.run_improvement_cycle()
                print(f"Improvement cycle completed: {cycle_result['status']}")

                # Wait for next cycle
                await asyncio.sleep(interval_hours * 3600)

            except Exception as e:
                print(f"Error in improvement cycle: {e}")
                await self._emit_event("cycle_error", {"error": str(e)})
                # Wait before retrying
                await asyncio.sleep(3600)  # 1 hour

    async def _emit_event(self, event_type: str, data: Dict[str, Any]):
        """Emit WebSocket event for dashboard updates."""
        if self.websocket:
            event = {
                "type": event_type,
                "data": data,
                "timestamp": time.time()
            }
            await self.websocket.send_json(event)