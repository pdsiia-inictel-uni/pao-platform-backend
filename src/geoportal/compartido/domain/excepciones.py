"""Raíz de las excepciones del dominio.

Permite que la capa de interfaces traduzca fallos de negocio a códigos HTTP sin
conocer cada excepción concreta, y evita que el dominio dependa de jerarquías
del framework.
"""

from __future__ import annotations


class DominioError(Exception):
    def __init__(self, mensaje: str) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje


class DatoDeDominioInvalido(DominioError):
    """Un valor no satisface las invariantes de su Value Object. HTTP 400."""


class CoordenadaInvalida(DatoDeDominioInvalido):
    """Una Coordenada no es representable en su Sistema de Referencia."""


class RecursoNoEncontrado(DominioError):
    """HTTP 404. El mensaje nunca distingue «no existe» de «no es tuyo»."""


class CapaNoEncontrada(RecursoNoEncontrado):
    """No existe una capa publicada con ese identificador.

    No distingue entre «no existe» y «existe pero no está publicada»: revelarlo
    permitiría enumerar el catálogo privado desde una API sin autenticación.
    """

    def __init__(self, slug: str) -> None:
        super().__init__(f"No existe una capa publicada con el identificador '{slug}'")


class Conflicto(DominioError):
    """HTTP 409: el recurso existe pero no está en el estado que la operación pide."""


class EntradaRechazada(DominioError):
    """HTTP 422: el archivo del usuario no sirve. El mensaje se entrega tal cual,
    porque describe su archivo —nunca la infraestructura— y sin él no sabría qué
    corregir."""


class PeticionInvalida(DominioError):
    """HTTP 400 con mensaje legible para quien usa mal la API."""


class CuotaAgotada(DominioError):
    """HTTP 429."""
