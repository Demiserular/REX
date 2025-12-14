from collections import defaultdict
from typing import Dict, List
from uuid import uuid4

import chromadb
from chromadb import Client
from sentence_transformers import SentenceTransformer
from sklearn.metrics.pairwise import cosine_similarity

from ..core.executor import AsyncModelExecutor
from ..core.models import ModelResponse, SynthesizedAnswer, SubQuery


class ConfidenceWeightedSynthesizer:
    """
    Synthesis strategies:
    1. Voting: Count model agreement, high consensus = high confidence
    2. Weighted: Use model-specific weights (GPT-4: 0.4, Claude: 0.3, etc.)
    3. Meta-LLM: Use GPT-4 to synthesize when responses diverge
    """

    def __init__(self, executor: AsyncModelExecutor):
        self.executor = executor
        self.embedding_model = SentenceTransformer('all-MiniLM-L6-v2')
        self.chroma_client = Client()
        self.embedding_collection = self.chroma_client.get_or_create_collection("response_embeddings")
        self.model_weights = {
            "gpt-4": 0.4,
            "claude-3.5-sonnet": 0.3,
            "gemini-2.0-flash": 0.2,
            "llama-3.3-70b": 0.1
        }

    async def synthesize(
        self,
        sub_queries: List[SubQuery],
        responses: List[ModelResponse]
    ) -> SynthesizedAnswer:
        """
        Algorithm:
        1. Group responses by sub-query
        2. For each sub-query group:
           a. Compute cross-model agreement (embedding similarity)
           b. High agreement (>0.8): Use voting
           c. Medium agreement (0.5-0.8): Use weighted average
           d. Low agreement (<0.5): Call meta-LLM to synthesize
        3. Combine sub-query answers into final answer
        4. Compute overall confidence and uncertainty
        """
        # Step 1: Group by sub-query
        grouped = self._group_responses(sub_queries, responses)

        # Step 2: Synthesize each group
        partial_answers = []
        for sub_q_id, sub_responses in grouped.items():
            agreement = self._compute_agreement(sub_responses)

            if agreement > 0.8:
                answer = self._voting_synthesis(sub_responses)
            elif agreement > 0.5:
                answer = self._weighted_synthesis(sub_responses)
            else:
                answer = await self._meta_llm_synthesis(sub_responses)

            partial_answers.append({
                "sub_query_id": sub_q_id,
                "answer": answer,
                "agreement": agreement
            })

        # Step 3: Combine partials
        final_answer = await self._combine_partials(partial_answers)

        # Step 4: Uncertainty quantification
        confidence = self._compute_overall_confidence(partial_answers)
        uncertainty_score = 1.0 - confidence

        # Get all contributing response IDs
        contributing_responses = [r.id for r in responses]

        return SynthesizedAnswer(
            query_id=responses[0].query_id if responses else uuid4(),
            answer=final_answer,
            confidence=confidence,
            contributing_responses=contributing_responses,
            synthesis_method="confidence_weighted",
            uncertainty_score=uncertainty_score
        )

    def _group_responses(self, sub_queries: List[SubQuery], responses: List[ModelResponse]) -> Dict[str, List[ModelResponse]]:
        """Group responses by sub-query ID."""
        grouped = defaultdict(list)
        sub_query_map = {sq.id: sq for sq in sub_queries}

        for response in responses:
            if response.query_id in sub_query_map:
                grouped[str(response.query_id)].append(response)

        return grouped

    def _compute_agreement(self, responses: List[ModelResponse]) -> float:
        """
        Use embedding cosine similarity:
        - Embed each response text
        - Compute pairwise similarities
        - Return average
        """
        if len(responses) < 2:
            return 1.0

        texts = [r.response_text for r in responses]

        # Check cache first
        embeddings = []
        for text in texts:
            cached = self.embedding_collection.get(where={"text": text})
            if cached['ids']:
                # Use cached embedding
                embedding = cached['embeddings'][0]
            else:
                # Compute and cache
                embedding = self.embedding_model.encode(text)
                self.embedding_collection.add(
                    ids=[str(uuid4())],
                    documents=[text],
                    embeddings=[embedding.tolist()]
                )
            embeddings.append(embedding)

        # Compute pairwise similarities
        sim_matrix = cosine_similarity(embeddings)

        # Average similarity (excluding self-similarities)
        n = len(embeddings)
        total_sim = sim_matrix.sum() - n  # Subtract diagonal
        avg_sim = total_sim / (n * (n - 1))

        return avg_sim

    def _voting_synthesis(self, responses: List[ModelResponse]) -> str:
        """Simple majority vote or highest confidence response."""
        # For simplicity, return the response with highest confidence
        best_response = max(responses, key=lambda r: r.confidence_score)
        return best_response.response_text

    def _weighted_synthesis(self, responses: List[ModelResponse]) -> str:
        """Weight by model quality and response confidence."""
        # Calculate weighted scores
        weighted_responses = []
        for r in responses:
            model_weight = self.model_weights.get(r.model_name, 0.1)
            total_weight = model_weight * r.confidence_score
            weighted_responses.append((r.response_text, total_weight))

        # Return the highest weighted response
        best_response = max(weighted_responses, key=lambda x: x[1])
        return best_response[0]

    async def _meta_llm_synthesis(self, responses: List[ModelResponse]) -> str:
        """
        Prompt GPT-4:
        "These models disagree on the answer. Synthesize a coherent response:
        - Model A says: {response_a}
        - Model B says: {response_b}
        Consider their confidence scores and reasoning."
        """
        prompt = "These models disagree on the answer. Synthesize a coherent response considering their confidence scores and reasoning:\n\n"

        for r in responses:
            prompt += f"- {r.model_name} (confidence: {r.confidence_score:.2f}): {r.response_text}\n"

        prompt += "\nProvide a single, coherent answer that best resolves the disagreements."

        response = await self.executor.query_single_model(prompt, "gpt-4", uuid4())
        return response.response_text

    async def _combine_partials(self, partial_answers: List[Dict]) -> str:
        """Combine partial answers into final coherent answer."""
        if len(partial_answers) == 1:
            return partial_answers[0]["answer"]

        prompt = "Combine these partial answers from different sub-queries into a single, coherent final answer:\n\n"

        for pa in partial_answers:
            prompt += f"- {pa['answer']}\n"

        prompt += "\nProvide a unified answer that integrates all the partial responses."

        response = await self.executor.query_single_model(prompt, "gpt-4", uuid4())
        return response.response_text

    def _compute_overall_confidence(self, partial_answers: List[Dict]) -> float:
        """Compute overall confidence based on agreement scores."""
        if not partial_answers:
            return 0.0

        avg_agreement = sum(pa["agreement"] for pa in partial_answers) / len(partial_answers)
        return avg_agreement