import json
import os
from typing import Any

from groq import Groq

MODEL_NAME = "llama-3.3-70b-versatile"


def _get_client() -> Groq:
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError(
            "GROQ_API_KEY is not set. "
            "Set it in PowerShell before running AI analysis."
        )
    return Groq(api_key=api_key)


def analyze_architecture(architecture_data: dict[str, Any]) -> str:
    """Explain the exact before/after snapshot evidence supplied by the Evolution page."""
    client = _get_client()

    # Keep both selected versions and their measured differences. Do not replace
    # the comparison with a generic sentence or silently discard the newer data.
    compact_data = {
        "selected_snapshots": architecture_data.get("snapshot", {}),
        "components_by_snapshot": architecture_data.get("components", {}),
        "relationships_by_snapshot": architecture_data.get("relationships", {}),
        "measured_changes": architecture_data.get("changes", {}),
    }
    serialized_data = json.dumps(
        compact_data, ensure_ascii=False, indent=2, default=str
    )

    prompt = f"""
You are an expert software architecture analyst reviewing an architecture evolution comparison.

The data below comes from two snapshots selected by the user in the Evolution page.
Treat the 'older' snapshot as the baseline and the 'newer' snapshot as the resulting version.

Rules:
- Base factual statements only on the supplied snapshot evidence and measured differences.
- Explicitly state the selected snapshot IDs and commit hashes.
- Explain added, removed, and modified components, and added/removed relationships.
- Distinguish a structural change from an architectural improvement: additions are not automatically improvements, and removals are not automatically regressions.
- Discuss risks or impacts only when supported by the supplied evidence; label uncertain interpretations as possibilities.
- If evidence is empty or a category has no changes, say so rather than inventing details.
- Do not claim to have inspected source code, runtime behavior, or metrics that are not included.
- Give a clear, practical explanation suitable for a project review.

Use these sections:
1. Selected Snapshot Comparison
2. Architecture Changes Observed
3. What Improved / What May Need Review
4. Potential Impact
5. Suggested Investigation Areas

Selected architecture evidence (JSON):
{serialized_data}
"""

    response = client.chat.completions.create(
        model=MODEL_NAME,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a careful software architecture analysis assistant. "
                    "Use only the structured evidence provided. Never invent "
                    "components, relationships, commits, or changes."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        temperature=0.2,
        max_tokens=1800,
    )
    return response.choices[0].message.content or ""
