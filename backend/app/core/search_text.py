def contains_pattern(term: str) -> str:
    """LIKE pattern that matches the term anywhere, with % and _ taken literally."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
