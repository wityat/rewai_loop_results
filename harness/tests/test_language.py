"""Language detection heuristics."""

from __future__ import annotations

from harness.language import (
    detect_language,
    is_test_path,
    language_distribution,
    primary_language,
)


def test_detect_common_languages():
    assert detect_language("src/main/java/Foo.java") == "java"
    assert detect_language("app/models/user.py") == "python"
    assert detect_language("web/button.tsx") == "ts"
    assert detect_language("cmd/server/main.go") == "go"
    assert detect_language("k8s/deploy.yaml") == "yaml"
    assert detect_language("doc/readme.md") == "markdown"


def test_detect_unknown_returns_other():
    assert detect_language("weird.xyzzy") == "other"
    assert detect_language("no_extension") == "other"


def test_is_test_path_common_patterns():
    assert is_test_path("src/test/java/FooTest.java")
    assert is_test_path("app/__tests__/button.test.tsx")
    assert is_test_path("spec/user_spec.rb")
    assert is_test_path("pkg/server/server_test.go")
    assert not is_test_path("src/main/java/Foo.java")


def test_primary_language_excludes_tests_and_docs():
    files = [
        ("src/main/java/Foo.java", 200),
        ("src/test/java/FooTest.java", 500),
        ("README.md", 30),
    ]
    assert primary_language(files) == "java"


def test_primary_language_fallback_to_non_code_when_nothing_else():
    files = [("README.md", 50), ("docs/usage.md", 20)]
    assert primary_language(files) == "markdown"


def test_primary_language_empty_returns_none():
    assert primary_language([]) is None


def test_language_distribution_counts_all():
    files = [
        ("a.java", 100),
        ("b.java", 50),
        ("c.py", 20),
        ("d.yaml", 10),
    ]
    dist = language_distribution(files)
    assert dist == {"java": 150, "python": 20, "yaml": 10}
