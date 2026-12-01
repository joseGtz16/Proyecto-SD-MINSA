"""Validación del token de cercado EN EL RECURSO protegido (el DWH).

Un lock distribuido no basta: un cliente que perdió el lock (pausa de GC, partición de red, Redis que pierde
datos) puede seguir ejecutando y escribir creyéndose todavía dueño. La defensa es que el propio recurso
rechace los tokens obsoletos. Aquí el recurso es la tabla `dw_fencing` del DWH (sembrada en el DDL, sin
creación en tiempo de ejecución, así que no hay carrera de "crear la fila"):

    UPDATE dw_fencing SET token = :t WHERE resource = :r AND token <= :t

La comprobación va DENTRO de la misma transacción que escribe los datos:
  * si el token es el mayor visto -> se actualiza (1 fila) y se sigue;
  * si ya hay uno MAYOR (otro titular más reciente escribió) -> 0 filas -> StaleLockError -> rollback;
  * el `<=` deja repetir la comprobación al mismo titular.
El UPDATE toma el bloqueo de la fila hasta el commit: dos titulares no escriben a la vez.

Garantías según el motor (no son las mismas):
  PostgreSQL (nube privada): la fila de cercado y los datos viajan en la transacción de la 2PC.
  Redshift (nube pública):   transacción local BEGIN..COMMIT; bajo aislamiento serializable el perdedor de un
                             conflicto falla (de forma segura). No hay 2PC con el catálogo.
"""
from __future__ import annotations


class StaleLockError(RuntimeError):
    """El token del titular es obsoleto: otro cliente más reciente ya escribió en el recurso."""


def assert_fence(cur, resource: str, token: int) -> None:
    cur.execute("UPDATE dw_fencing SET token = %s WHERE resource = %s AND token <= %s", (token, resource, token))
    if cur.rowcount == 1:
        return
    cur.execute("SELECT token FROM dw_fencing WHERE resource = %s", (resource,))
    row = cur.fetchone()
    if row is None:
        # Fallar CERRADO: sin fila no se puede demostrar que el titular sea el vigente.
        raise StaleLockError(f"dw_fencing sin la fila {resource!r}: el esquema del DWH no esta inicializado")
    raise StaleLockError(f"token de cercado obsoleto para {resource!r}: tengo {token}, el recurso ya vio {row[0]}")
