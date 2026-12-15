"""Límites para archivos ZIP y XLSX de las fuentes externas."""
from pathlib import PurePosixPath
from zipfile import ZipFile

MAX_DOWNLOAD = 384 * 1024**2
MAX_EXPANDED = 1536 * 1024**2


def validate_archive(archive: ZipFile) -> None:
    members = archive.infolist()
    if len(members) > 10000 or sum(m.file_size for m in members) > MAX_EXPANDED:
        raise ValueError("El archivo supera el límite de extracción")
    for member in members:
        path = PurePosixPath(member.filename.replace(chr(92), "/"))
        if path.is_absolute() or ".." in path.parts or ":" in member.filename:
            raise ValueError("Ruta de archivo no válida")
        if member.file_size > 1024**3 or member.file_size > 1000 * max(1, member.compress_size):
            raise ValueError("Tamaño de entrada ZIP excesivo")
