"""Rutas de los reportes PDF relativas al directorio de reportes.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-12

`rag.report.file_path` guardaba la ruta ABSOLUTA del PDF en el disco donde se
subió (`C:\\...\\reports\\4\\uuid.pdf`). Mover la carpeta —a otro disco, a otro
servidor o a un almacenamiento propio de reportes— dejaba esas filas apuntando a
un archivo inexistente. Desde ahora se guarda `4/uuid.pdf`, relativa a
APP_REPORTES_DIRECTORIO, y el backend la resuelve al leerla.

La estructura en disco es siempre `{proyecto_id}/{archivo}.pdf`, así que la ruta
relativa son los dos últimos componentes de la absoluta, con cualquier separador.
"""

from __future__ import annotations

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(r"""
        UPDATE rag.report
           SET file_path = regexp_replace(file_path, '^.*[\\/]([0-9]+)[\\/]([^\\/]+)$', '\1/\2')
         WHERE file_path ~ '[\\/][0-9]+[\\/][^\\/]+$'
    """)
    op.execute("COMMENT ON COLUMN rag.report.file_path IS "
               "'Ruta del PDF relativa a APP_REPORTES_DIRECTORIO: {proyecto_id}/{archivo}.pdf'")


def downgrade() -> None:
    # La ruta absoluta original no se puede reconstruir: depende de dónde estuviera
    # el directorio en cada máquina. Las rutas relativas siguen siendo válidas.
    pass
