from statistics import mean
from typing import Dict, List, Optional, Tuple

from scipy.stats import ttest_ind

from ..core.models import ExecutionTrace, SynthesizedAnswer


class MetaCognitiveAuditor:
    """
    Decides: Continue querying? Return answer? Trigger self-improvement?

    Key insight: Good reasoning has:
    - High cross-model agreement
    - Consistent logic across sub-queries
    - Low epistemic uncertainty
    - Diminishing returns over iterations
    """

    def __init__(self, uncertainty_threshold: float = 0.2):
        self.uncertainty_threshold = uncertainty_threshold
        self.min_improvement_rate = 0.05  # 5% per iteration

    async def evaluate(
        self,
        synthesis: SynthesizedAnswer,
        knowledge_state: dict,
        iteration: int
    ) -> Tuple[bool, Optional[List[str]]]:
        """
        Returns: (should_continue, refinement_topics)

        Decision tree:
        1. If uncertainty < threshold → STOP (confident answer)
        2. If iteration > 0 and improvement < 5% → STOP (diminishing returns)
        3. If max iterations → STOP (resource limit)
        4. Else → CONTINUE with refinement suggestions
        """

        # Compute epistemic uncertainty
        uncertainty = synthesis.uncertainty_score

        # Check improvement rate with statistical significance
        if iteration > 0:
            prev_confidence = knowledge_state.get("prev_confidence", 0)
            improvement = synthesis.confidence - prev_confidence

            # Use t-test for significance (though with small samples, it's approximate)
            if "confidence_history" in knowledge_state:
                history = knowledge_state["confidence_history"]
                if len(history) >= 3:
                    # Compare current confidence to historical average
                    t_stat, p_value = ttest_ind([synthesis.confidence], history, equal_var=False)
                    if p_value > 0.05 and improvement < self.min_improvement_rate:
                        return False, None  # No significant improvement

            if improvement < self.min_improvement_rate:
                return False, None  # Diminishing returns

        # Confidence check
        if uncertainty < self.uncertainty_threshold:
            return False, None  # Confident enough

        # Generate refinement suggestions
        refinement_topics = self._identify_uncertain_areas(synthesis)

        return True, refinement_topics

    def _identify_uncertain_areas(self, synthesis: SynthesizedAnswer) -> List[str]:
        """
        Analyze which sub-queries had low confidence.
        Return list of topics to query deeper on.

        Example: If color pattern synthesis had confidence 0.4,
        return ["color transformation rules", "specific color mappings"]
        """
        # Since synthesis is combined, infer from uncertainty level
        if synthesis.uncertainty_score > 0.7:
            return [
                "deeper analysis of core concepts",
                "alternative reasoning approaches",
                "verification of assumptions",
                "exploration of edge cases"
            ]
        elif synthesis.uncertainty_score > 0.5:
            return [
                "refinement of key insights",
                "additional evidence gathering",
                "cross-validation with known examples"
            ]
        else:
            return [
                "minor clarifications",
                "precision improvements"
            ]

    async def check_for_failure_patterns(
        self,
        recent_traces: List[ExecutionTrace]
    ) -> Optional[Dict]:
        """
        Background task: Monitor recent traces for systematic failures.

        Triggers self-improvement if:
        - Accuracy on task type < 50% over last 20 traces
        - Same failure pattern repeats 3+ times
        - Average iterations per query > 5 (inefficiency)
        """
        if len(recent_traces) < 10:  # Reduced threshold for testing
            return None

        # Check accuracy
        recent_successes = [1 if t.success else 0 for t in recent_traces[-20:]]
        if recent_successes:
            avg_accuracy = mean(recent_successes)
            if avg_accuracy < 0.5:
                return {
                    "trigger": "low_accuracy",
                    "accuracy": avg_accuracy,
                    "recommendation": "Review and improve synthesis strategies"
                }

        # Check for consistent high uncertainty failures
        failure_uncertainties = [
            t.synthesis.uncertainty_score
            for t in recent_traces[-20:]
            if not t.success and t.synthesis.uncertainty_score > 0.7
        ]
        if len(failure_uncertainties) >= 3:
            return {
                "trigger": "consistent_high_uncertainty",
                "failure_count": len(failure_uncertainties),
                "recommendation": "Improve uncertainty quantification and refinement strategies"
            }

        # Check iteration efficiency (approximate using response count)
        avg_responses_per_query = mean(
            len(t.responses) for t in recent_traces[-20:] if t.responses
        ) if recent_traces else 0

        if avg_responses_per_query > 50:  # Rough proxy for high iterations
            return {
                "trigger": "high_resource_usage",
                "avg_responses": avg_responses_per_query,
                "recommendation": "Optimize query decomposition and early stopping criteria"
            }

        return None