"""A Finding is one piece of personal data located in a text."""
from __future__ import annotations

from dataclasses import dataclass

from .categories import Category

_PRIORITY = {c: i for i, c in enumerate(Category)}


@dataclass(frozen=True)
class Finding:
    category: Category
    start: int
    end: int
    value: str
    key: str = ""   # what to hash for the token (e.g. a person's canonical name); defaults to `value`
    guessed: bool = False   # an uncertain guess from a nearby label (mostly names): OCR noise must not trigger it, and it is never re-checked
    label_based: bool = False   # a certain value that was recognised only because of a label next to it (a PIN, an account number...): re-scanning a finished file must not pair a leftover label with some other number

    @property
    def identity(self) -> str:
        return self.key or self.value


def resolve_overlaps(findings: list[Finding]) -> list[Finding]:
    """Merge overlapping findings into one, in a fixed order, so the result never depends on
    the order detectors ran in. The merged finding keeps the category of its longest member."""
    ordered = sorted(findings, key=lambda f: (f.start, -(f.end - f.start), _PRIORITY[f.category], f.value))
    merged: list[Finding] = []
    group: list[Finding] = []
    group_end = -1
    for finding in ordered:
        if group and finding.start < group_end:
            group.append(finding)
            group_end = max(group_end, finding.end)
        else:
            if group:
                merged.append(_merge(group))
            group, group_end = [finding], finding.end
    if group:
        merged.append(_merge(group))
    return merged


def _merge(group: list[Finding]) -> Finding:
    if len(group) == 1:
        return group[0]
    longest = min(group, key=lambda f: (-(f.end - f.start), _PRIORITY[f.category]))
    start, end = min(f.start for f in group), max(f.end for f in group)
    return Finding(longest.category, start, end, longest.value, longest.key, all(f.guessed for f in group), all(f.label_based for f in group))
