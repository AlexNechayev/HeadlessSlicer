"""Printables paste-link metadata lookup (PRD F2 v1.1).

Everything that knows about Printables lives in this package; the upstream query is in
:mod:`headlessslicer.printables.client`.
"""

from headlessslicer.printables.client import HEALTH_MODEL_ID, PrintablesClient
from headlessslicer.printables.errors import ErrorCode, PrintablesError
from headlessslicer.printables.models import (
    PrintablesAuthor,
    PrintablesFile,
    PrintablesHealth,
    PrintablesLicense,
    PrintablesModel,
)
from headlessslicer.printables.urls import parse_model_id

__all__ = [
    "HEALTH_MODEL_ID",
    "ErrorCode",
    "PrintablesAuthor",
    "PrintablesClient",
    "PrintablesError",
    "PrintablesFile",
    "PrintablesHealth",
    "PrintablesLicense",
    "PrintablesModel",
    "parse_model_id",
]
