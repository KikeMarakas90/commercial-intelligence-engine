# CIE-IMP-001 v0.1.1 — Adenda

Base: CIE-IMP-001 v0.1.0 (se conserva sin cambios). Revisión: CIE-IDR-001.
Aprobada por el autor el 2026-12-26.

## D01 · G1-11 Cost validity

Criterio: cero valores de COGS negativos o NULL. COGS = 0 está permitido.
Aplica a datasets sintéticos de Foundation. CT-001 no cambia.

## D02 · S00 Stable Baseline

Régimen experimental de referencia con población elegible fija, parámetros
estructurales invariantes en el tiempo, estacionalidad recurrente, variabilidad
estocástica y sin intervenciones explícitas. Estabilidad significa estabilidad
estructural, no resultados constantes.

Configuración: `initial_customer_share = 1.0`. Respecto de la sección 7.4, la
adquisición queda inactiva en v0.1.0.

## D03 · Evidencia de G2

Los 15 checks siguen siendo obligatorios y se ejecutan en cada corrida.
G2-09, G2-11, G2-12 y G2-13 usan fixtures controlados.

En corridas con intervenciones, G2-12 y G2-13 exigen además que la corrida real
coincida, antes del primer inicio de intervención, con un S00 a escala completa
con la misma semilla y configuración. En S00 solo aplica el fixture.

Cada resultado declara `check_id`, `verification_scope`, `evidence_type` y
`fixture_version`.

## Hallazgos abiertos

- RF-01: G1-18 detecta fugas solo por nombre de columna.
- RF-02: G2-15 verifica que exista el hash del lock, no su completitud.
- G2-11 solo perturba el ruido de costo.
- La conservación del último release no se ha probado sobre un release real.
