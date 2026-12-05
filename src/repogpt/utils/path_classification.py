from pathlib import PurePosixPath


def is_test_path(relative_path: str) -> bool:
    """Classify a repository-relative POSIX path using the collector's test convention."""
    path = PurePosixPath(relative_path)
    return (
        any(part in {"test", "tests"} for part in path.parts[:-1])
        or path.name.startswith(("test_", "test-"))
        or path.name.endswith("_test.py")
        or path.name == "conftest.py"
    )
