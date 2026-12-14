"""The pandas code generator must see the sheet's columns, not only the agent's instruction."""

import pandas as pd
import pytest

from ai_data_analysis_agent.tools import excel_tools

DF = pd.DataFrame(
    {
        "Quantity": [3, 5, 2],
        "Region": ["North", "South", "North"],
        "Payment Method": ["Credit Card", "Online", "Gift Card"],
    }
)


@pytest.fixture
def pipeline(monkeypatch):
    """Runs the pipeline with fake data, LLM and sandbox; returns the prompts sent."""
    prompts: list[str] = []
    monkeypatch.setattr(excel_tools, "resolve_file_path", lambda config: "fake.xlsx")
    monkeypatch.setattr(excel_tools, "load_dataframe", lambda path, sheet=None: DF)

    def run(instruction: str, sandbox=lambda code, df: "10") -> str:
        def fake_llm(prompt: str) -> str:
            prompts.append(prompt)
            return "result = df['Quantity'].sum()"

        monkeypatch.setattr(excel_tools, "call_llm", fake_llm)
        monkeypatch.setattr(excel_tools, "_run_generated_code", sandbox)
        return excel_tools.run_excel_pipeline.func(instruction, config={})

    run.prompts = prompts
    return run


def test_prompt_lists_columns_and_values(pipeline):
    assert pipeline("Sum the Quantity column in Sheet1") == "10"

    prompt = pipeline.prompts[0]
    assert "Sum the Quantity column in Sheet1" in prompt
    assert "3 rows" in prompt
    for line in excel_tools.describe_columns(DF):
        assert line in prompt
    assert "'Credit Card'" in prompt  # categorical values are listed in full
    assert "no\nsheet to select" in prompt


def test_retry_keeps_columns_and_adds_error(pipeline):
    calls = []

    def flaky_sandbox(code, df):
        calls.append(code)
        if len(calls) == 1:
            raise KeyError("Sheet")
        return "10"

    assert pipeline("Sum the Quantity column", sandbox=flaky_sandbox) == "10"

    retry_prompt = pipeline.prompts[1]
    assert "- Quantity | dtype=int64" in retry_prompt
    assert "Your previous attempt failed with: 'Sheet'" in retry_prompt


def test_schema_tool_uses_same_column_description(monkeypatch):
    monkeypatch.setattr(excel_tools, "resolve_file_path", lambda config: "fake.xlsx")
    monkeypatch.setattr(excel_tools, "load_dataframe", lambda path, sheet=None: DF)

    schema = excel_tools.excel_schema.func(config={})

    assert schema.splitlines()[3:] == excel_tools.describe_columns(DF)
