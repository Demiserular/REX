from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, Field, UUID4, computed_field


class Query(BaseModel):
    """Represents user input query."""
    id: UUID4
    text: str
    timestamp: datetime
    metadata: Optional[Dict[str, Any]] = None


class SubQuery(BaseModel):
    """Decomposed query fragment."""
    id: UUID4
    parent_id: UUID4
    text: str
    category: str = Field(pattern=r"^(spatial|color|logic|pattern)$")
    priority: int = Field(ge=1, le=10)


class ModelResponse(BaseModel):
    """Single LLM response."""
    query_id: UUID4
    model_name: str
    response_text: str
    confidence_score: float = Field(ge=0.0, le=1.0)
    latency_ms: float
    tokens_used: int
    cost_usd: float
    timestamp: datetime


class SynthesizedAnswer(BaseModel):
    """Combined result from multiple responses."""
    query_id: UUID4
    answer: str
    confidence: float = Field(ge=0.0, le=1.0)
    contributing_responses: List[UUID4]
    synthesis_method: str
    uncertainty_score: float = Field(ge=0.0, le=1.0)


class ExecutionTrace(BaseModel):
    """Full reasoning path for a query."""
    trace_id: UUID4
    query: Query
    sub_queries: List[SubQuery]
    responses: List[ModelResponse]
    synthesis: SynthesizedAnswer
    success: bool
    total_latency_ms: float
    total_cost_usd: float

    @computed_field
    @property
    def total_tokens(self) -> int:
        """Total tokens used across all responses."""
        return sum(response.tokens_used for response in self.responses)

    @computed_field
    @property
    def response_count(self) -> int:
        """Number of model responses."""
        return len(self.responses)

    def to_json(self) -> str:
        """Serialize to JSON string."""
        return self.model_dump_json()

    @classmethod
    def from_json(cls, json_str: str) -> "ExecutionTrace":
        """Deserialize from JSON string."""
        return cls.model_validate_json(json_str)


class ImprovementCycle(BaseModel):
    """Self-edit iteration for system improvement."""
    cycle_id: UUID4
    strategy_version: int
    failed_traces: List[UUID4]
    test_suite: List[Query]
    edits_applied: List[Dict[str, Any]]
    accuracy_before: float = Field(ge=0.0, le=1.0)
    accuracy_after: float = Field(ge=0.0, le=1.0)
    statistical_significance: bool

    @computed_field
    @property
    def accuracy_improvement(self) -> float:
        """Improvement in accuracy."""
        return self.accuracy_after - self.accuracy_before

    def to_json(self) -> str:
        """Serialize to JSON string."""
        return self.model_dump_json()

    @classmethod
    def from_json(cls, json_str: str) -> "ImprovementCycle":
        """Deserialize from JSON string."""
        return cls.model_validate_json(json_str)