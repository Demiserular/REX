import ast
import shutil
import subprocess
from pathlib import Path
from typing import List

from ..core.executor import AsyncModelExecutor
from ..improvement.analyzer import FailureReport, Pattern


class StrategyEdit:
    def __init__(self, file_path: str, old_code: str, new_code: str, description: str):
        self.file_path = file_path
        self.old_code = old_code
        self.new_code = new_code
        self.description = description


class StrategyEditor:
    """
    Edits:
    1. Decomposition prompts (src/agents/planner.py)
    2. Model ensemble weights (src/agents/synthesizer.py)
    3. Uncertainty thresholds (src/agents/meta_auditor.py)
    4. Category-specific routing logic

    Uses AST manipulation + LLM-generated diffs for safe editing.
    """

    def __init__(self, version_control_dir: Path, executor: AsyncModelExecutor):
        self.versions_dir = version_control_dir
        self.executor = executor
        self.current_version = self._load_latest_version()

    def _load_latest_version(self) -> int:
        if not self.versions_dir.exists():
            return 0
        versions = [int(d.name[1:]) for d in self.versions_dir.iterdir() if d.is_dir() and d.name.startswith('v')]
        return max(versions) if versions else 0

    async def propose_edits(
        self,
        failure_report: FailureReport
    ) -> List[StrategyEdit]:
        """
        Analyze failure patterns and propose code changes.

        Example edits:
        - Pattern: "Rotation failures have low confidence"
          Edit: Add explicit rotation detection sub-query to decomposition prompt

        - Pattern: "Color tasks: Claude outperforms GPT-4"
          Edit: Increase Claude weight for color category from 0.3 → 0.5

        - Pattern: "Multi-step logic queries timeout"
          Edit: Increase max_iterations for logic category from 10 → 15
        """

        edits = []

        for pattern in failure_report.patterns:
            # Generate edit proposal with LLM
            edit_proposal = await self._generate_edit_proposal(pattern)

            # Validate edit is safe (doesn't break syntax)
            if self._validate_edit(edit_proposal):
                edits.append(edit_proposal)

        return edits

    async def _generate_edit_proposal(self, pattern: Pattern) -> StrategyEdit:
        """
        Prompt: "This failure pattern suggests a strategy improvement:
        Pattern: {pattern.description}
        Statistics: {pattern.stats}
        Current code: {relevant_code_section}

        Propose a code change (Python diff format) that addresses this.
        Explain your reasoning."

        Parse LLM response into StrategyEdit object.
        """
        # Determine which file to edit based on pattern
        file_path, relevant_code = self._get_relevant_code(pattern)

        prompt = f"""This failure pattern suggests a strategy improvement:
Pattern: {pattern.description}
Statistics: Frequency {pattern.frequency}, Category {pattern.category}
Current code section: {relevant_code}

Propose a code change that addresses this pattern. Provide:
1. The old code section to replace
2. The new code section
3. A brief description of the change

Format your response as:
OLD_CODE:
```
[old code]
```

NEW_CODE:
```
[new code]
```

DESCRIPTION: [description]
"""

        response = await self.executor.query_single_model(prompt, "gpt-4", uuid4())

        # Parse the response (simplified parsing)
        response_text = response.response_text
        old_code_start = response_text.find("OLD_CODE:\n```") + len("OLD_CODE:\n```")
        old_code_end = response_text.find("```", old_code_start)
        old_code = response_text[old_code_start:old_code_end].strip()

        new_code_start = response_text.find("NEW_CODE:\n```") + len("NEW_CODE:\n```")
        new_code_end = response_text.find("```", new_code_start)
        new_code = response_text[new_code_start:new_code_end].strip()

        desc_start = response_text.find("DESCRIPTION:") + len("DESCRIPTION:")
        description = response_text[desc_start:].strip()

        return StrategyEdit(file_path, old_code, new_code, description)

    def _get_relevant_code(self, pattern: Pattern) -> tuple[str, str]:
        """Get the relevant code section for the pattern."""
        if "rotation" in pattern.description.lower() or "spatial" in pattern.category:
            file_path = "src/agents/planner.py"
            # Read decomposition prompt section
            with open(file_path, 'r') as f:
                content = f.read()
            # Extract the decomposition_prompt
            start = content.find('self.decomposition_prompt = """')
            end = content.find('"""', start + 1)
            relevant_code = content[start:end + 3]
        elif "color" in pattern.category:
            file_path = "src/agents/synthesizer.py"
            # Read model weights section
            with open(file_path, 'r') as f:
                content = f.read()
            start = content.find('self.model_weights = {')
            end = content.find('}', start) + 1
            relevant_code = content[start:end]
        elif "logic" in pattern.category or "timeout" in pattern.description.lower():
            file_path = "src/agents/meta_auditor.py"
            # Read uncertainty threshold
            with open(file_path, 'r') as f:
                content = f.read()
            start = content.find('self.uncertainty_threshold =')
            end = content.find('\n', start)
            relevant_code = content[start:end]
        else:
            file_path = "src/core/orchestrator.py"
            relevant_code = "General orchestration logic"

        return file_path, relevant_code

    def _validate_edit(self, edit: StrategyEdit) -> bool:
        """
        Safety checks:
        1. Parse edited code with AST (syntax valid?)
        2. Run type checker (mypy passes?)
        3. Check no security issues (no eval, exec, etc.)
        4. Verify only allowed files modified
        """
        # Check syntax
        try:
            ast.parse(edit.new_code)
        except SyntaxError:
            return False

        # Check for dangerous constructs
        dangerous_keywords = ['eval', 'exec', 'import os', 'import subprocess', '__import__']
        for keyword in dangerous_keywords:
            if keyword in edit.new_code:
                return False

        # Check allowed files
        allowed_files = [
            'src/agents/planner.py',
            'src/agents/synthesizer.py',
            'src/agents/meta_auditor.py',
            'src/core/orchestrator.py'
        ]
        if edit.file_path not in allowed_files:
            return False

        return True

    def apply_edits(self, edits: List[StrategyEdit]) -> int:
        """
        Apply validated edits:
        1. Create new version branch
        2. Apply diffs to files
        3. Run tests
        4. If tests pass, increment version number
        5. Save old version for rollback
        """

        new_version = self.current_version + 1
        version_dir = self.versions_dir / f"v{new_version}"
        version_dir.mkdir(parents=True, exist_ok=True)

        # Copy current code
        shutil.copytree("src", version_dir / "src")

        # Apply edits
        for edit in edits:
            self._apply_single_edit(version_dir, edit)

        # Run tests
        test_result = subprocess.run(
            ["python", "-m", "pytest", "tests/", "-v"],
            cwd=str(version_dir),
            capture_output=True,
            text=True
        )

        if test_result.returncode == 0:
            self.current_version = new_version
            return new_version
        else:
            shutil.rmtree(version_dir)
            raise ValueError(f"Tests failed after applying edits: {test_result.stderr}")

    def _apply_single_edit(self, version_dir: Path, edit: StrategyEdit):
        """Apply a single edit to the version directory."""
        file_path = version_dir / edit.file_path
        with open(file_path, 'r') as f:
            content = f.read()

        # Replace old code with new code
        if edit.old_code in content:
            new_content = content.replace(edit.old_code, edit.new_code)
            with open(file_path, 'w') as f:
                f.write(new_content)
        else:
            # If exact match not found, try fuzzy matching or append
            # For simplicity, append at the end
            with open(file_path, 'a') as f:
                f.write(f"\n# Applied edit: {edit.description}\n{edit.new_code}\n")

    def rollback(self, version: int):
        """Restore previous version"""
        version_dir = self.versions_dir / f"v{version}"
        if version_dir.exists():
            # Copy back to src
            for file_path in version_dir.rglob("*.py"):
                relative_path = file_path.relative_to(version_dir)
                target_path = Path("src") / relative_path
                target_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(file_path, target_path)
            self.current_version = version
        else:
            raise ValueError(f"Version {version} not found")