# CIE Computational Foundation v0.1.0

Implementación de CIE-IMP-001. Estado: **ejecutada parcialmente, NO certificada**.

## Ejecutar

```bash
pip install -e ".[test]"
pytest -q
python -m cie run --scenario S00 --seed 42
python -m cie run --scenario S08-A --seed 42
streamlit run dashboard/app.py
```

Sin instalar el paquete: `export PYTHONPATH=src`.
Otros comandos: `inspect --run-id`, `verify --run-id`, `releases`.
Códigos de salida: 0 PASS, 1 FAIL, 2 incompleto, 3 configuración.

## Replit (r3)

```bash
pip install -r requirements.lock
pip install -e . --no-deps
pytest -q
for s in S00 S01 S02 S03 S08-A; do /usr/bin/env python -m cie run --scenario $s --seed 42; done
python -m cie releases
```

Fuera del entorno fijado en `requirements.lock`, G2-15 falla y no se publica. Es intencional. La generación y cada reverificación registran el runtime por separado; una nueva publicación vuelve a comprobar el entorno.

## Estado de verificación

El baseline r3 se ejecutó con Python 3.12 y almacenamiento DuckDB/Parquet real.
CIE-RA-002 implementa solo R01–R06; la suite completa pasó con 108 pruebas y las
24 familias de aceptación quedaron cubiertas, incluidos los cinco escenarios
fundacionales y una repetición de S00 en un proceso nuevo. Evidencia y matriz:
`docs/evidence/RA-002-acceptance.md` y `docs/evidence/ra2/`. Adendas vigentes:
v0.1.1 y v0.1.2.

La revisión CIE-RVS-003 reprodujo las 108 pruebas e identificó cinco hallazgos
residuales. Los ajustes focalizados F01–F05 y sus resultados están documentados en
`docs/evidence/RA-002-residual-adjustments.md`. La revisión independiente de cierre
sigue pendiente. Esto no declara cierre ni certificación; RF-01 y RF-02 siguen
abiertos. La publicación admite un solo escritor y no promete transacciones
distribuidas ni durabilidad ante pérdida repentina de energía.

## Decisiones

Aprobadas en CIE-IDR-001: G1-11, población fija en S00 y fixtures en G2.
El resto sigue como propuesta.

- ID-03: `initial_customer_share = 1.0`. Con 0.70 y adquisición uniforme, S00
  crecía (382, 435 y 491 clientes activos en 2023-2025).
- ID-04/05: parámetros en `config/defaults.yaml` (`generative`).
- ID-06: S03 sube 50% el peso de CAT-001.
- G1-11: COGS = 0 se acepta; NULL y negativos se rechazan (adenda v0.1.1).
- G2-09, 11, 12, 13 usan fixtures en cada corrida; con intervenciones, 12 y 13 comparan
  además la corrida real contra un S00 a escala completa (adenda v0.1.1).
- INT-R06 rechaza ventanas superpuestas sobre un target aunque el alcance difiera.
- Canal de la transacción = canal preferido del cliente.
- Los `*.canon.jsonl` son los bytes que se hashean; no sustituyen a Parquet.

## Limitaciones

- El lock fija versiones, no hashes de artefactos; AC-01 sigue pendiente.
- G1-18 detecta campos privados por nombre, no por contenido.
- Sin abandono ni reactivación; una línea por pedido.
- Reproducibilidad entre plataformas no probada.
- El registro FT-001..028 no tiene correspondencia uno a uno (p. ej. FT-006 es implícita).
