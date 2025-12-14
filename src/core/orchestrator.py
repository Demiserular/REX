import asyncio
from datetime import datetime
from typing import Any, Dict, List, Tuple

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from ..agents.meta_auditor import MetaCognitiveAuditor
from ..agents.planner import QueryDecomposer
from ..agents.synthesizer import Synthesizer
from ..core.executor import AsyncModelExecutor
from ..core.models import ExecutionTrace, ModelResponse, Query, SynthesizedAnswer, SubQuery


class ParallelQueryOrchestrator:
    """
    Main orchestration engine:
    Query → Decompose → Parallel Execute → Synthesize → Audit → (Loop or Return)
    """

    def __init__(
        self,
        executor: AsyncModelExecutor,
        decomposer: QueryDecomposer,
        synthesizer: Synthesizer,
        auditor: MetaCognitiveAuditor,
        db_url: str = "sqlite:///traces.db",
        websocket=None
    ):
        self.executor = executor
        self.decomposer = decomposer
        self.synthesizer = synthesizer
        self.auditor = auditor
        self.max_iterations = 10
        self.uncertainty_threshold = 0.2

        # Database setup
        self.engine = create_engine(db_url)
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)

        # WebSocket for real-time updates
        self.websocket = websocket

    async def process_query(
        self,
        query: Query,
        models: List[str] = None
    ) -> Tuple[SynthesizedAnswer, ExecutionTrace]:
        """
        Full pipeline:
        1. Decompose query into sub-queries
        2. For each sub-query, query all models in parallel
        3. Collect ModelResponses (N sub-queries × M models = N*M calls)
        4. Group responses by sub-query
        5. Pass to Synthesizer
        6. Check uncertainty with MetaCognitiveAuditor
        7. If uncertain, generate follow-up queries and iterate
        8. Return final answer + trace
        """
        iteration = 0
        current_knowledge = {}
        start_time = datetime.now()

        while iteration < self.max_iterations:
            # Decompose or refine queries
            sub_queries = await self.decomposer.decompose(query)

            # Parallel execution
            all_responses = []
            response_tasks = []
            for sub_q in sub_queries:
                task = self.executor.query_all_models(sub_q.text, sub_q.id, models)
                response_tasks.append(task)

            # Use asyncio.gather with return_exceptions=True
            raw_results = await asyncio.gather(*response_tasks, return_exceptions=True)

            for result in raw_results:
                if isinstance(result, list):
                    all_responses.extend(result)
                # Log exceptions but continue

            # Filter valid responses
            valid_responses = [r for r in all_responses if isinstance(r, ModelResponse)]

            # Synthesize
            synthesis = await self.synthesizer.synthesize(sub_queries, valid_responses)

            # Audit
            should_continue, refinement_needed = await self.auditor.evaluate(
                synthesis, current_knowledge, iteration
            )

            total_latency_ms = (datetime.now() - start_time).total_seconds() * 1000
            total_cost_usd = sum(r.cost_usd for r in valid_responses)

            if not should_continue or synthesis.uncertainty_score < self.uncertainty_threshold:
                trace = self._build_trace(
                    query, sub_queries, valid_responses, synthesis,
                    True, total_latency_ms, total_cost_usd
                )
                await self._save_trace(trace)
                await self._emit_websocket_event("query_completed", {
                    "query_id": str(query.id),
                    "answer": synthesis.answer,
                    "confidence": synthesis.confidence
                })
                return synthesis, trace

            # Refine query for next iteration
            query = self._refine_query(query, synthesis.uncertainty_score, refinement_needed)
            iteration += 1

            # Update knowledge
            current_knowledge[str(query.id)] = synthesis

        # Max iterations reached
        trace = self._build_trace(
            query, sub_queries, valid_responses, synthesis,
            False, total_latency_ms, total_cost_usd
        )
        await self._save_trace(trace)
        await self._emit_websocket_event("query_max_iterations", {"query_id": str(query.id)})
        return synthesis, trace

    async def process_batch(
        self,
        queries: List[Query],
        models: List[str] = None,
        max_concurrent: int = 100
    ) -> List[Tuple[SynthesizedAnswer, ExecutionTrace]]:
        """
        Process multiple queries with concurrency limit.
        Use asyncio.Semaphore to control parallelism.
        """
        semaphore = asyncio.Semaphore(max_concurrent)

        async def process_single(q: Query):
            async with semaphore:
                return await self.process_query(q, models)

        tasks = [process_single(q) for q in queries]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Filter out exceptions
        valid_results = [r for r in results if isinstance(r, tuple)]
        return valid_results

    def _build_trace(
        self,
        query: Query,
        sub_queries: List[SubQuery],
        responses: List[ModelResponse],
        synthesis: SynthesizedAnswer,
        success: bool,
        total_latency_ms: float,
        total_cost_usd: float
    ) -> ExecutionTrace:
        """Build ExecutionTrace object."""
        return ExecutionTrace(
            trace_id=query.id,  # Use query.id as trace_id for simplicity
            query=query,
            sub_queries=sub_queries,
            responses=responses,
            synthesis=synthesis,
            success=success,
            total_latency_ms=total_latency_ms,
            total_cost_usd=total_cost_usd
        )

    def _refine_query(self, query: Query, uncertainty_score: float, refinement_needed: str) -> Query:
        """Refine query based on uncertainty areas."""
        refined_text = f"{query.text}\n\nAdditional context needed: {refinement_needed}"
        return Query(
            id=query.id,  # Keep same ID for tracing
            text=refined_text,
            timestamp=datetime.now(),
            metadata=query.metadata
        )

    async def _save_trace(self, trace: ExecutionTrace):
        """Save ExecutionTrace to SQLite."""
        session = self.SessionLocal()
        try:
            session.add(trace)
            session.commit()
        except Exception as e:
            session.rollback()
            raise e
        finally:
            session.close()

    async def _emit_websocket_event(self, event_type: str, data: Dict[str, Any]):
        """Emit WebSocket event for real-time updates."""
        if self.websocket:
            event = {"type": event_type, "data": data, "timestamp": datetime.now().isoformat()}
            await self.websocket.send_json(event)