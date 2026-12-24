"""Pluggable ATS connector adapters."""

from aggregator.connectors.base import BaseAtsConnector, ConnectorRegistry
from aggregator.connectors.workday import WorkdayConnector

__all__ = ["BaseAtsConnector", "ConnectorRegistry", "WorkdayConnector"]
