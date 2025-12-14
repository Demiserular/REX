import asyncio
from datetime import datetime
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
from tqdm.asyncio import tqdm

from ..benchmarks.arc_agi import ARCSolverAgent, ARCTaskLoader


class BenchmarkResult:
    def __init__(
        self,
        dataset: str,
        strategy_version: str,
        num_tasks: int,
        accuracy: float,
        avg_latency_seconds: float,
        avg_cost_usd: float,
        total_cost_usd: float,
        timestamp: datetime,
        results: List[Dict]
    ):
        self.dataset = dataset
        self.strategy_version = strategy_version
        self.num_tasks = num_tasks
        self.accuracy = accuracy
        self.avg_latency_seconds = avg_latency_seconds
        self.avg_cost_usd = avg_cost_usd
        self.total_cost_usd = total_cost_usd
        self.timestamp = timestamp
        self.results = results


class ImprovementExperiment:
    def __init__(self, baseline_version: int, iterations: List[Dict]):
        self.baseline_version = baseline_version
        self.iterations = iterations


class BenchmarkRunner:
    """
    Run full benchmark evaluation with progress tracking.
    """

    def __init__(
        self,
        solver: ARCSolverAgent,
        task_loader: ARCTaskLoader,
        db_session=None,
        improvement_engine=None
    ):
        self.solver = solver
        self.loader = task_loader
        self.db = db_session
        self.improvement_engine = improvement_engine

    async def run_benchmark(
        self,
        dataset: str = "validation",
        sample_size: Optional[int] = None,
        strategy_version: Optional[int] = None
    ) -> BenchmarkResult:
        """
        Execute benchmark:
        1. Load tasks (or sample)
        2. Solve each with progress tracking
        3. Compute metrics
        4. Save results to CSV
        """

        # Load tasks
        if sample_size:
            tasks = self.loader.get_validation_set(sample_size)
        else:
            tasks = list(self.loader.tasks.values())  # All tasks

        print(f"Running benchmark on {len(tasks)} tasks...")

        results = []
        total_cost = 0.0

        # Solve with progress bar
        for task in tqdm(tasks, desc="Solving tasks"):
            try:
                start_time = datetime.now()
                solution = await self.solver.solve_task(task)
                solve_time = (datetime.now() - start_time).total_seconds()

                expected_output = task.get_expected_output()
                is_correct = False
                if expected_output:
                    is_correct = self.loader.verify_solution(
                        solution.predicted_output,
                        expected_output
                    )

                # Estimate cost and iterations (simplified)
                cost_usd = 0.01  # Placeholder
                iterations_used = 1  # Placeholder

                results.append({
                    "task_id": task.task_id,
                    "correct": is_correct,
                    "confidence": solution.confidence,
                    "latency_s": solve_time,
                    "cost_usd": cost_usd,
                    "iterations": iterations_used
                })
                total_cost += cost_usd
            except Exception as e:
                results.append({
                    "task_id": task.task_id,
                    "correct": False,
                    "error": str(e)
                })

        # Compute metrics
        valid_results = [r for r in results if "correct" in r and isinstance(r["correct"], bool)]
        accuracy = sum(r["correct"] for r in valid_results) / len(valid_results) if valid_results else 0

        latencies = [r["latency_s"] for r in results if "latency_s" in r]
        avg_latency = np.mean(latencies) if latencies else 0

        avg_cost = total_cost / len(results) if results else 0

        # Save to CSV
        df = pd.DataFrame(results)
        timestamp_str = datetime.now().isoformat().replace(":", "-")
        csv_path = f"data/results/benchmark_{dataset}_{timestamp_str}.csv"
        df.to_csv(csv_path, index=False)
        print(f"Results saved to {csv_path}")

        benchmark_result = BenchmarkResult(
            dataset=dataset,
            strategy_version=strategy_version or "current",
            num_tasks=len(tasks),
            accuracy=accuracy,
            avg_latency_seconds=avg_latency,
            avg_cost_usd=avg_cost,
            total_cost_usd=total_cost,
            timestamp=datetime.now(),
            results=results
        )

        # Save to database if available
        if self.db:
            self.db.add(benchmark_result)
            self.db.commit()

        return benchmark_result

    async def run_improvement_experiment(
        self,
        baseline_version: int,
        num_cycles: int = 5,
        baseline_accuracy: float = 0.3
    ) -> ImprovementExperiment:
        """
        Run multiple improvement cycles and track accuracy progression:

        Iteration 0: Baseline (30% accuracy)
        Iteration 1: After improvement cycle 1 (38% accuracy)
        Iteration 2: After improvement cycle 2 (45% accuracy)
        ...
        """

        experiment = ImprovementExperiment(
            baseline_version=baseline_version,
            iterations=[]
        )

        current_accuracy = baseline_accuracy

        for i in range(num_cycles):
            print(f"\n🔄 Improvement Cycle {i+1}/{num_cycles}")

            if self.improvement_engine:
                # Run improvement
                cycle = await self.improvement_engine.run_improvement_cycle()
                current_version = cycle.get("strategy_version", baseline_version + i + 1)
            else:
                current_version = baseline_version + i + 1

            # Benchmark current strategy
            result = await self.run_benchmark(
                dataset="validation",
                sample_size=50,  # Quick validation
                strategy_version=current_version
            )

            improvement_delta = result.accuracy - current_accuracy
            current_accuracy = result.accuracy

            experiment.iterations.append({
                "cycle": i + 1,
                "version": current_version,
                "accuracy": result.accuracy,
                "improvement_delta": improvement_delta
            })

            print(f"Accuracy: {result.accuracy:.1%} ({improvement_delta:+.1%})")

        return experiment