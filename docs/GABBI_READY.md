# Governance mapping to SPREAD NEXT.AI and GABBI

The mapping is inferred from publicly indexed descriptions of `spread.com.br/next-ai/`, rechecked on 2026-09-11. An automated challenge prevented direct access during that check. This project implements a governance structure and makes no compatibility claim. A working integration would require a documented GABBI API contract. If the public terminology changes, update this mapping. The neutral governance document is anchored in public standards. [Project briefing](../BRIEFING_COPILOTO_NORMATIVO.md) · [AI governance](GOVERNANCA_IA.md)

## NEXT.AI pillars

| Pillar | Project evidence |
|---|---|
| Strategy & Alignment | `config/governanca.yaml::proposito` and `::classificacao_risco` record the domain, audience, prohibited uses, and written risk rationale. |
| Governance & Compliance | `::autonomia` and `::controles[]` record autonomy and guardrails with test evidence. [AI governance](GOVERNANCA_IA.md) |
| Operations | `governanca/coerencia.py` and `GET /governanca/coerencia` check the system record against implementation on each request. |
| Observability & Monitoring | Phase 7 Langfuse traces include `id_sistema` and `versao_ficha`. The last measurements are exposed through `GET /governanca/metricas`. |
| Value Generation | `governanca/metricas.py::roi_estimado` distinguishes assumptions from measurements. |

## Publicly described GABBI capabilities

| Public capability | Corresponding project artifact |
|---|---|
| Visibility into models, agents, and AI applications in use | `GET /governanca/inventario`, generated from code as described in briefing section 16.1 |
| Policies, roles, and controls for ethical, safe, compliant use | `config/governanca.yaml::controles[]` with test evidence |
| Continuous performance, behavior, cost, and risk monitoring | Langfuse per-trace instrumentation and `GET /governanca/metricas`, which labels missing measurements |
| Traceability, audit, and standards alignment | NIST AI RMF, ISO/IEC 42001, EU AI Act, and LGPD mapping in [AI governance](GOVERNANCA_IA.md) |
| ROI measurement | `governanca/metricas.py::roi_estimado` |

## Include the evaluation judge in inventory

`eval-judge/camada-3` evaluates the user-facing model's answers. Its provider, cost, and failure modes need to be understood separately from those of the response system. Both implemented systems are represented in the inventory.

## ROI and measurement

The project records an assumed duration for a manual regulatory search. The source of that number is an estimate. Measured cost per query would require a Langfuse read integration. It remains unimplemented, as described in the MEASURE section and the header of `governanca/metricas.py`. This preserves the same distinction between assumptions and observations used in the retrieval ablation.

The repository has no GABBI client. This comparison is a structure and terminology mapping that can be reviewed independently.
