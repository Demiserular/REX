import json
import random
import re
from pathlib import Path
from typing import Dict, List, Optional
from uuid import uuid4

import numpy as np


class ARCTask:
    def __init__(self, task_id: str, train: List[Dict], test: List[Dict]):
        self.task_id = task_id
        self.train = train
        self.test = test

    def get_test_input(self) -> Optional[List[List[int]]]:
        """Get the first test input grid."""
        return self.test[0]['input'] if self.test else None

    def get_expected_output(self) -> Optional[List[List[int]]]:
        """Get the expected output for the first test."""
        return self.test[0].get('output') if self.test and 'output' in self.test[0] else None


class ARCTaskLoader:
    """
    Load ARC-AGI-2 tasks from JSON files.
    Dataset structure:
    {
      "train": [
        {"input": [[0,1],[1,0]], "output": [[1,0],[0,1]]}
      ],
      "test": [
        {"input": [[...]], "output": null}
      ]
    }
    """

    def __init__(self, dataset_path: Path = Path("data/arc_tasks/")):
        self.dataset_path = dataset_path
        self.tasks: Dict[str, ARCTask] = {}
        self._load_tasks()

    def _load_tasks(self) -> None:
        """
        Load from arc-agi-2 repository or download:
        https://github.com/fchollet/ARC-AGI/tree/master/data

        Parse JSON files into ARCTask objects.
        """
        if not self.dataset_path.exists():
            print(f"Dataset path {self.dataset_path} does not exist. Please download ARC-AGI dataset.")
            return

        for json_file in self.dataset_path.glob("*.json"):
            try:
                with open(json_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)

                task_id = json_file.stem
                self.tasks[task_id] = ARCTask(task_id, data["train"], data["test"])
            except Exception as e:
                print(f"Error loading {json_file}: {e}")

        print(f"Loaded {len(self.tasks)} ARC tasks")

    def get_task(self, task_id: str) -> Optional[ARCTask]:
        """Retrieve specific task by ID"""
        return self.tasks.get(task_id)

    def get_validation_set(self, size: int = 100) -> List[ARCTask]:
        """Get random sample from validation set"""
        all_tasks = list(self.tasks.values())
        if len(all_tasks) <= size:
            return all_tasks

        random.shuffle(all_tasks)
        return all_tasks[:size]

    def get_all_tasks(self) -> List[ARCTask]:
        """Get all loaded tasks"""
        return list(self.tasks.values())

    def format_task_for_llm(self, task: ARCTask) -> str:
        """
        Convert grid arrays to text format for LLM:

        "You are given a pattern recognition task. Study the examples:

        Example 1:
        Input grid (3x3):
        0 1 0
        1 0 1
        0 1 0

        Output grid (3x3):
        1 0 1
        0 1 0
        1 0 1

        Example 2:
        [... more examples ...]

        What is the transformation rule? Apply it to this test input:
        [test input grid]

        Provide your answer as a grid in the same format."
        """
        prompt = "You are given a pattern recognition task. Study the examples and determine the transformation rule:\n\n"

        for i, example in enumerate(task.train):
            input_grid = example['input']
            output_grid = example['output']

            prompt += f"Example {i+1}:\n"
            prompt += f"Input grid ({len(input_grid)}x{len(input_grid[0])}):\n"
            for row in input_grid:
                prompt += " ".join(map(str, row)) + "\n"

            prompt += f"\nOutput grid ({len(output_grid)}x{len(output_grid[0])}):\n"
            for row in output_grid:
                prompt += " ".join(map(str, row)) + "\n"
            prompt += "\n"

        if task.test:
            test_input = task.get_test_input()
            if test_input:
                prompt += "Apply the transformation rule to this test input:\n"
                for row in test_input:
                    prompt += " ".join(map(str, row)) + "\n"
                prompt += "\nProvide your answer as a grid in the same format, with rows separated by newlines and numbers separated by spaces."

        return prompt

    def parse_llm_response(self, response: str) -> List[List[int]]:
        """
        Extract grid from LLM text response.
        Handle variations: "Output: [[0,1],[1,0]]" or formatted grids.
        """
        # First, try to find JSON-like grid
        json_match = re.search(r'\[\[.*?\]\]', response, re.DOTALL)
        if json_match:
            try:
                grid = eval(json_match.group(0))
                if isinstance(grid, list) and all(isinstance(row, list) for row in grid):
                    return grid
            except:
                pass

        # Try to parse formatted grid (numbers separated by spaces)
        lines = response.split('\n')
        grid = []

        for line in lines:
            line = line.strip()
            if line and all(c in '0123456789 ' for c in line):
                try:
                    row = [int(x) for x in line.split() if x.isdigit()]
                    if row:  # Only add non-empty rows
                        grid.append(row)
                except ValueError:
                    continue

        # If we got a reasonable grid, return it
        if grid and all(len(row) == len(grid[0]) for row in grid):
            return grid

        # Fallback: try to find any grid-like structure
        # Look for lines with consistent number patterns
        potential_grids = []
        current_grid = []

        for line in lines:
            line = line.strip()
            if not line:
                if current_grid:
                    potential_grids.append(current_grid)
                    current_grid = []
                continue

            try:
                row = [int(x) for x in line.split() if x.isdigit()]
                if row:
                    current_grid.append(row)
            except:
                if current_grid:
                    potential_grids.append(current_grid)
                    current_grid = []

        if current_grid:
            potential_grids.append(current_grid)

        # Return the largest valid grid
        valid_grids = [g for g in potential_grids if g and all(len(r) == len(g[0]) for r in g)]
        if valid_grids:
            return max(valid_grids, key=lambda g: len(g) * len(g[0]) if g else 0)

        # Last resort: return empty grid
        return []

    def verify_solution(
        self,
        predicted_grid: List[List[int]],
        expected_grid: List[List[int]]
    ) -> bool:
        """Exact match comparison"""
        if not predicted_grid or not expected_grid:
            return False

        # Convert to numpy for easier comparison
        try:
            pred_np = np.array(predicted_grid)
            exp_np = np.array(expected_grid)

            return np.array_equal(pred_np, exp_np)
        except:
            # Fallback to list comparison
            return predicted_grid == expected_grid

    def download_dataset(self):
        """
        Download ARC-AGI dataset from GitHub.
        This should be called during setup.
        """
        import urllib.request
        import zipfile

        url = "https://github.com/fchollet/ARC-AGI/archive/master.zip"
        zip_path = self.dataset_path.parent / "arc-agi.zip"

        print("Downloading ARC-AGI dataset...")
        urllib.request.urlretrieve(url, zip_path)

        print("Extracting dataset...")
        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
            # Extract only the data directory
            for member in zip_ref.namelist():
                if member.startswith('ARC-AGI-master/data/') and member.endswith('.json'):
                    zip_ref.extract(member, self.dataset_path.parent)

        # Move files to correct location
        extracted_dir = self.dataset_path.parent / "ARC-AGI-master" / "data"
        if extracted_dir.exists():
            for json_file in extracted_dir.glob("*.json"):
                json_file.rename(self.dataset_path / json_file.name)

            # Clean up
            import shutil
            shutil.rmtree(self.dataset_path.parent / "ARC-AGI-master")

        zip_path.unlink()
        print("Dataset downloaded and extracted.")


class PatternHypothesis:
    def __init__(self, spatial_transform: str, color_mapping: Dict[int, int],
                 adjacency_rules: str, confidence: float):
        self.spatial_transform = spatial_transform
        self.color_mapping = color_mapping
        self.adjacency_rules = adjacency_rules
        self.confidence = confidence

    def to_dict(self) -> Dict:
        return {
            "spatial_transform": self.spatial_transform,
            "color_mapping": self.color_mapping,
            "adjacency_rules": self.adjacency_rules,
            "confidence": self.confidence
        }


class VerificationResult:
    def __init__(self, accuracy: float, confidence: float, errors: List[str]):
        self.accuracy = accuracy
        self.confidence = confidence
        self.errors = errors


class ARCSolution:
    def __init__(self, task_id: str, predicted_output: List[List[int]],
                 hypothesis: PatternHypothesis, confidence: float):
        self.task_id = task_id
        self.predicted_output = predicted_output
        self.hypothesis = hypothesis
        self.confidence = confidence


class ARCSolverAgent:
    """
    ARC-specific solving strategy:
    1. Decompose into pattern types: spatial, color, size, adjacency
    2. Multi-model hypothesis generation
    3. Verify hypothesis against training examples
    4. Apply to test input
    """

    def __init__(self, orchestrator, loader: ARCTaskLoader):
        self.orchestrator = orchestrator
        self.loader = loader

    async def solve_task(self, task: ARCTask) -> ARCSolution:
        """
        Solving process:
        """

        # Step 1: Analyze training examples
        pattern_queries = [
            "Does this transformation involve rotation or reflection?",
            "How do colors change from input to output?",
            "Do cell values depend on neighboring cells?",
            "Is there size/scaling transformation?",
            "Are there repeating patterns or symmetries?"
        ]

        # Parallel query all models for each question
        pattern_responses = []
        for query in pattern_queries:
            context = self._format_examples_as_context(task.train)
            full_query = f"{context}\n\n{query}"
            responses = await self.orchestrator.executor.query_all_models(full_query, uuid4())
            pattern_responses.extend(responses)

        # Synthesize pattern hypothesis
        hypothesis = await self._synthesize_hypothesis(pattern_responses)

        # Verify hypothesis on training examples
        verification = self._verify_hypothesis(hypothesis, task.train)

        if verification.accuracy < 0.8:
            # Refine hypothesis
            hypothesis = await self._refine_hypothesis(hypothesis, verification.errors, task.train)

        # Apply to test input
        test_input = task.get_test_input()
        if test_input:
            solution = await self._apply_hypothesis(hypothesis, test_input)
        else:
            solution = []

        return ARCSolution(
            task_id=task.task_id,
            predicted_output=solution,
            hypothesis=hypothesis,
            confidence=verification.confidence
        )

    def _format_examples_as_context(self, train_examples: List[Dict]) -> str:
        """Format training examples as context for queries."""
        context = "Training examples:\n"
        for i, example in enumerate(train_examples):
            context += f"\nExample {i+1}:\nInput:\n"
            for row in example['input']:
                context += " ".join(map(str, row)) + "\n"
            context += "Output:\n"
            for row in example['output']:
                context += " ".join(map(str, row)) + "\n"
        return context

    async def _synthesize_hypothesis(
        self,
        responses: List
    ) -> PatternHypothesis:
        """
        Combine model responses into concrete transformation rule:
        - Spatial: "90° clockwise rotation"
        - Color: "Red → Blue, Blue → Green, Green → Red (cyclic shift)"
        - Logic: "Fill cells where neighbors sum to even number"
        """

        # Use meta-LLM to synthesize
        synthesis_prompt = f"""
        These models analyzed a pattern transformation task:
        {chr(10).join([f"- {r.model_name}: {r.response_text[:200]}..." for r in responses if hasattr(r, 'model_name')])}

        Synthesize a concrete, executable transformation rule.
        Format as JSON:
        {{
          "spatial_transform": "rotation_90_cw | reflection_horizontal | none",
          "color_mapping": {{"0": 1, "1": 0}},  // or {{}}
          "adjacency_rules": "description of any adjacency-based rules",
          "confidence": 0.85
        }}
        """

        response = await self.orchestrator.executor.query_single_model(synthesis_prompt, "gpt-4", uuid4())

        try:
            import json
            data = json.loads(response.response_text)
            return PatternHypothesis(
                spatial_transform=data.get("spatial_transform", "none"),
                color_mapping=data.get("color_mapping", {}),
                adjacency_rules=data.get("adjacency_rules", ""),
                confidence=data.get("confidence", 0.5)
            )
        except:
            # Fallback hypothesis
            return PatternHypothesis("none", {}, "", 0.5)

    def _verify_hypothesis(
        self,
        hypothesis: PatternHypothesis,
        train_examples: List[Dict]
    ) -> VerificationResult:
        """
        Apply hypothesis to training inputs, check against expected outputs.
        Return accuracy and specific errors for refinement.
        """
        correct = 0
        errors = []

        for i, example in enumerate(train_examples):
            try:
                predicted = self._apply_hypothesis_sync(hypothesis, example['input'])
                expected = example['output']

                if self.loader.verify_solution(predicted, expected):
                    correct += 1
                else:
                    errors.append(f"Example {i+1}: Predicted {predicted}, Expected {expected}")
            except Exception as e:
                errors.append(f"Example {i+1}: Error applying hypothesis: {e}")

        accuracy = correct / len(train_examples) if train_examples else 0
        confidence = hypothesis.confidence * accuracy  # Combine hypothesis confidence with verification

        return VerificationResult(accuracy, confidence, errors)

    async def _refine_hypothesis(
        self,
        hypothesis: PatternHypothesis,
        errors: List[str],
        train_examples: List[Dict]
    ) -> PatternHypothesis:
        """Refine hypothesis based on verification errors."""
        refine_prompt = f"""
        The current hypothesis failed verification:
        Hypothesis: {hypothesis.to_dict()}
        Errors: {chr(10).join(errors[:3])}  # First 3 errors

        Training examples:
        {self._format_examples_as_context(train_examples)}

        Provide an improved hypothesis in the same JSON format.
        """

        response = await self.orchestrator.executor.query_single_model(refine_prompt, "gpt-4", uuid4())

        try:
            import json
            data = json.loads(response.response_text)
            return PatternHypothesis(
                spatial_transform=data.get("spatial_transform", hypothesis.spatial_transform),
                color_mapping=data.get("color_mapping", hypothesis.color_mapping),
                adjacency_rules=data.get("adjacency_rules", hypothesis.adjacency_rules),
                confidence=data.get("confidence", hypothesis.confidence)
            )
        except:
            return hypothesis  # Return original if parsing fails

    async def _apply_hypothesis(
        self,
        hypothesis: PatternHypothesis,
        test_input: List[List[int]]
    ) -> List[List[int]]:
        """Apply hypothesis to test input using LLM."""
        apply_prompt = f"""
        Apply this transformation hypothesis to the input grid:

        Hypothesis: {hypothesis.to_dict()}

        Input grid:
        {chr(10).join(" ".join(map(str, row)) for row in test_input)}

        Output the transformed grid in the same format as the input.
        """

        response = await self.orchestrator.executor.query_single_model(apply_prompt, "gpt-4", uuid4())
        return self.loader.parse_llm_response(response.response_text)

    def _apply_hypothesis_sync(
        self,
        hypothesis: PatternHypothesis,
        input_grid: List[List[int]]
    ) -> List[List[int]]:
        """Synchronous version for verification (simplified implementation)."""
        # This is a simplified implementation - in practice, you'd implement
        # the actual transformation logic based on the hypothesis

        # For spatial transforms
        grid = np.array(input_grid)

        if hypothesis.spatial_transform == "rotation_90_cw":
            grid = np.rot90(grid, k=-1)
        elif hypothesis.spatial_transform == "rotation_180":
            grid = np.rot90(grid, k=2)
        elif hypothesis.spatial_transform == "rotation_90_ccw":
            grid = np.rot90(grid, k=1)
        elif hypothesis.spatial_transform == "reflection_horizontal":
            grid = np.flipud(grid)
        elif hypothesis.spatial_transform == "reflection_vertical":
            grid = np.fliplr(grid)

        # Apply color mapping
        if hypothesis.color_mapping:
            for old_val, new_val in hypothesis.color_mapping.items():
                grid[grid == old_val] = new_val

        # Note: Adjacency rules would require more complex implementation
        # For now, return the transformed grid

        return grid.tolist()

    def visualize_grid(self, grid: List[List[int]], title: str = "Grid") -> None:
        """Optional visualization using matplotlib."""
        try:
            import matplotlib.pyplot as plt
            plt.figure(figsize=(4, 4))
            plt.imshow(grid, cmap='tab10', interpolation='nearest')
            plt.title(title)
            plt.axis('off')
            plt.show()
        except ImportError:
            print(f"{title}: {grid}")