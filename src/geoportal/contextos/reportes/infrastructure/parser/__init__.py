"""Extractor determinista del reporte de resultados de aguajales (FASE 1)."""

from .modelos import (
    Advertencia,
    Asset,
    CodigoAdvertencia,
    CodigoError,
    HechoResumen,
    Reporte,
    ResultadoImagen,
    Vuelo,
)
from .parser import parsear
from .serializacion import a_dict, a_json

__all__ = [
    "Advertencia",
    "Asset",
    "CodigoAdvertencia",
    "CodigoError",
    "HechoResumen",
    "Reporte",
    "ResultadoImagen",
    "Vuelo",
    "a_dict",
    "a_json",
    "parsear",
]
