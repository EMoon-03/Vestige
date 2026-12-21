"""Turns ids into words a reviewer recognizes."""

from __future__ import annotations


def access_name(entitlement: str, application: str) -> str:
    """For example: "payment approve" in Finance ERP."""
    return f'"{entitlement.replace("_", " ")}" in {application}'
