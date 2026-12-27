# CIE-IMP-001 v0.1.2 — Adenda

Complementa v0.1.0 y v0.1.1. Aprobada por el autor el 2026-12-26.

## G2-15 Environment traceability

Además de registrar runtime y dependencias, el check falla si:

- una versión fijada en `requirements.lock` difiere de la instalada o no está instalada;
- una línea del lock no tiene la forma `nombre==versión`;
- una dependencia directa no está fijada.

No detecta paquetes transitivos instalados que falten en el lock, ni verifica hashes de artefactos.

## G2-11 Stream independence

El fixture (versión 0.2.0) perturba tres parámetros por separado: ruido de costo,
ruido de precio y dispersión del peso de demanda. Cada uno debe alterar solo lo
que depende de él. No cubre todos los subflujos.

## 10.5 Consumo

El explorador consulta el release vigente con una conexión de solo lectura.
La inspección de candidatos es una vista separada y etiquetada.
`publication_status` es histórico; el release vigente lo define `current_release.json`.
