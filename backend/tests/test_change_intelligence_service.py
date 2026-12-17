from app.services.change_intelligence_service import (
    MAX_DEPENDENT_SOURCE_FILE_CHARS,
    _dependent_source_prompt_context,
)


def test_dependent_prompt_context_includes_all_files_with_bounded_redacted_source():
    files = [
        {
            "component_name": f"Service {index}",
            "path": f"services/service-{index}/main.py",
            "source": "x" * (MAX_DEPENDENT_SOURCE_FILE_CHARS + 50),
            "structure": {},
        }
        for index in range(7)
    ]
    files[0]["source"] = "api_key=secret-value"

    context = _dependent_source_prompt_context(files)

    assert [row["path"] for row in context] == [row["path"] for row in files]
    assert len(context[0]["source"]) <= MAX_DEPENDENT_SOURCE_FILE_CHARS
    assert "secret-value" not in context[0]["source"]
