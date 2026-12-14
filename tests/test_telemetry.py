"""Telemetry must be a no-op unless an Application Insights connection string is set."""

from fastapi import FastAPI

from ai_data_analysis_agent.core import telemetry


def test_disabled_without_connection_string(monkeypatch):
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    called = []
    monkeypatch.setattr(
        "azure.monitor.opentelemetry.configure_azure_monitor",
        lambda **kwargs: called.append(kwargs),
    )
    assert telemetry.configure_telemetry(FastAPI()) is False
    assert called == []
