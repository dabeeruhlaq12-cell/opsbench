"""Core types shared by every task family.

A *family* is a procedural generator for one kind of operations problem. Given a
seeded random generator it renders a workspace of messy business documents, a
task prompt, and a hidden ground truth. Every family also ships:

* ``solve(files)``: an independent reference solver that reads **only** the
  rendered workspace files. The test suite checks that it scores 1.0 on every
  public instance, which proves the documents contain everything needed and
  that the ground truth is consistent with them.
* ``grade(answer, truth)``: a deterministic grader that returns partial credit
  as a list of named checks.
"""

from __future__ import annotations

import json
import random
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

ANSWER_FILE = "answer.json"
TASK_FILE = "TASK.md"
META_FILE = "task.json"


@dataclass(frozen=True)
class Check:
    """One graded criterion. ``weight`` lets a family weigh checks unevenly."""

    name: str
    ok: bool
    detail: str = ""
    weight: float = 1.0
    credit: float | None = None  # fractional credit in [0, 1]; defaults to ok

    @property
    def earned(self) -> float:
        value = (1.0 if self.ok else 0.0) if self.credit is None else self.credit
        return max(0.0, min(1.0, value)) * self.weight


@dataclass(frozen=True)
class Grade:
    checks: tuple[Check, ...]
    error: str | None = None

    @property
    def score(self) -> float:
        if self.error is not None or not self.checks:
            return 0.0
        total = sum(c.weight for c in self.checks)
        return round(sum(c.earned for c in self.checks) / total, 6)

    @property
    def passed(self) -> bool:
        return self.error is None and bool(self.checks) and self.score >= 1.0 - 1e-9

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "passed": self.passed,
            "error": self.error,
            "checks": [
                {"name": c.name, "ok": c.ok, "earned": round(c.earned, 6), "weight": c.weight, "detail": c.detail} for c in self.checks
            ],
        }

    @classmethod
    def failure(cls, message: str) -> Grade:
        return cls(checks=(), error=message)


@dataclass(frozen=True)
class Instance:
    family: str
    split: str
    index: int
    difficulty: int
    prompt: str
    files: dict[str, str]
    truth: dict[str, Any]
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def instance_id(self) -> str:
        return f"{self.family}-{self.split}-{self.index:03d}"

    def workspace(self) -> dict[str, str]:
        """Everything the agent sees. The ground truth is never included."""
        meta = {
            "instance_id": self.instance_id,
            "family": self.family,
            "difficulty": self.difficulty,
            "answer_file": ANSWER_FILE,
        }
        out = dict(self.files)
        out[TASK_FILE] = self.prompt
        out[META_FILE] = json.dumps(meta, indent=2, sort_keys=True) + "\n"
        return out


class Family(ABC):
    """Base class for a task family."""

    id: str = ""
    title: str = ""
    category: str = ""
    summary: str = ""

    @abstractmethod
    def generate(self, rng: random.Random, difficulty: int) -> tuple[str, dict[str, str], dict[str, Any]]:
        """Return ``(prompt, files, truth)``. Must use only ``rng`` for randomness."""

    @abstractmethod
    def solve(self, files: dict[str, str]) -> dict[str, Any]:
        """Reference solution computed from the workspace files alone."""

    @abstractmethod
    def grade(self, answer: Any, truth: dict[str, Any]) -> Grade:
        """Deterministic grading with partial credit."""


# --------------------------------------------------------------------------
# Grading helpers
# --------------------------------------------------------------------------


def as_dict(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise GradeError(f"`{name}` must be a JSON object")
    return value


class GradeError(ValueError):
    """Raised when an answer is malformed beyond partial credit."""


def to_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.replace(",", "").replace("₹", "").strip())
        except ValueError:
            return None
    return None


def money_check(name: str, got: Any, want: float, tol: float = 1.0, weight: float = 1.0) -> Check:
    """Exact-to-the-rupee money comparison (default tolerance ₹1)."""
    num = to_number(got)
    ok = num is not None and abs(num - want) <= tol + 1e-9
    return Check(name, ok, f"expected {want:.2f}, got {got!r}", weight=weight)


def equal_check(name: str, got: Any, want: Any, weight: float = 1.0) -> Check:
    return Check(name, got == want, f"expected {want!r}, got {got!r}", weight=weight)


def set_check(name: str, got: Any, want: list[str] | set[str], weight: float = 1.0) -> Check:
    """F1 credit for an unordered set of string labels; full credit only on exact match."""
    want_set = {str(w) for w in want}
    if not isinstance(got, list):
        return Check(name, False, f"expected a list, got {type(got).__name__}", weight=weight, credit=0.0)
    got_set = {str(g) for g in got}
    if not want_set and not got_set:
        return Check(name, True, "both empty", weight=weight)
    tp = len(got_set & want_set)
    precision = tp / len(got_set) if got_set else 0.0
    recall = tp / len(want_set) if want_set else 0.0
    f1 = 0.0 if tp == 0 else 2 * precision * recall / (precision + recall)
    ok = got_set == want_set
    missing = sorted(want_set - got_set)
    extra = sorted(got_set - want_set)
    return Check(name, ok, f"missing={missing} extra={extra}", weight=weight, credit=1.0 if ok else f1)


def safe_grade(fn):  # type: ignore[no-untyped-def]
    """Decorator: turn malformed answers into a zero grade instead of a crash."""

    def wrapper(self, answer, truth):  # type: ignore[no-untyped-def]
        try:
            return fn(self, answer, truth)
        except GradeError as exc:
            return Grade.failure(str(exc))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            return Grade.failure(f"malformed answer: {exc.__class__.__name__}: {exc}")

    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper
