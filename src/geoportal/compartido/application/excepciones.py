"""Fallos de servicios externos. Se traducen a 503 con un mensaje genérico.

El detalle (URL interna, respuesta del servicio) se queda en el log: en una API
pública sin autenticación, un error locuaz es un mapa de la infraestructura
para quien la sondea (OWASP A05).
"""

from __future__ import annotations


class ServicioNoDisponible(Exception):
    mensaje_publico = "Un servicio necesario no está disponible en este momento"

    def __init__(self, detalle: str) -> None:
        super().__init__(detalle)
        self.detalle = detalle


class ServidorMapasNoDisponible(ServicioNoDisponible):
    mensaje_publico = "El servicio de mapas no está disponible en este momento"


class ModeloNoDisponible(ServicioNoDisponible):
    mensaje_publico = "El modelo de lenguaje no está disponible en este momento"
