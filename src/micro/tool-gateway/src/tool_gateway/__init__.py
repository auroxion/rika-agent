"""Consent-gated host access for Aira Desktop agent tools."""

from .models import GatewayDecision, HostToolPolicy, ToolRequest
from .service import HostGatewayError, HostToolGateway

__all__ = ["GatewayDecision", "HostGatewayError", "HostToolGateway", "HostToolPolicy", "ToolRequest"]
