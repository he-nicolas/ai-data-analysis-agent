"""OpenTelemetry export to Azure Monitor (Application Insights).

Enabled only when APPLICATIONINSIGHTS_CONNECTION_STRING is set (in Azure); otherwise a
no-op, so local runs and tests are unaffected. Collected:
- HTTP requests to the FastAPI backend (health probes excluded),
- OpenAI / Azure OpenAI calls with GenAI semantic conventions (model, token usage,
  duration; prompt and completion content are NOT captured - LangSmith covers that),
- log records of the `ai_data_analysis_agent` loggers, correlated with the request.

Ingestion authenticates with Entra ID (DefaultAzureCredential: the managed identity in
Azure), so no instrumentation key is needed.
"""

import os

from fastapi import FastAPI

from ai_data_analysis_agent.core.logging import get_logger

logger = get_logger(__name__)

_configured = False


def configure_telemetry(app: FastAPI) -> bool:
    """Set up Azure Monitor export and instrument the app. Returns True if enabled."""
    global _configured
    connection_string = os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING")
    if not connection_string:
        return False
    if _configured:
        return True

    from azure.identity import DefaultAzureCredential
    from azure.monitor.opentelemetry import configure_azure_monitor
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.openai_v2 import OpenAIInstrumentor

    configure_azure_monitor(
        connection_string=connection_string,
        credential=DefaultAzureCredential(),
        logger_name="ai_data_analysis_agent",
        # The app object already exists, so it is instrumented explicitly below.
        instrumentation_options={"fastapi": {"enabled": False}},
    )
    FastAPIInstrumentor.instrument_app(app, excluded_urls="health")
    OpenAIInstrumentor().instrument()

    _configured = True
    logger.info("Azure Monitor telemetry enabled")
    return True
