"""A small module for demonstrating branch-aware TestGen output."""


def grade(score: int) -> str:
    """Return a letter grade for an integer score between zero and 100."""
    if not 0 <= score <= 100:
        raise ValueError("score must be between 0 and 100")
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 60:
        return "C"
    return "D"
