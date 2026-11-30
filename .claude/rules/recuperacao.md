---
paths: ["src/copiloto/recuperacao/**"]
---

# Retrieval rules

## Pipeline

`denso` + `esparso` → `fusao` (RRF) → `rerank` (FlashRank) → `k_final` passages.

Dense and sparse retrieval complement each other. BM25 distinguishes identifiers such as `4.658` and `4.568`. Dense search assists conceptual questions such as "requisitos para contratação de nuvem". Require measured evidence before removing either stage.

## Parameters

Read retrieval width, threshold, and fusion weight from `config/parametros.toml` under `[recuperacao]`. Add behavior parameters to the TOML. Use the phase 3 ablation to revise initial values. Record any measured change in the README.

## Vector adapter and ONNX

`adapters/base.py` defines a `Protocol` implemented by `chroma.py` and `azure_ai_search.py`. Import `chromadb` only inside `adapters/`.

Load one ONNX model at a time. FastEmbed and FlashRank share CPU `onnxruntime`. Load on demand and reuse the instance outside loops.

## Measurement and context

Measure retrieval changes with `recall@k` and `MRR` on `evals/golden.jsonl`. Develop against three phase 1 regulations. Use the full corpus after the sample passes. Report counts, IDs, or metrics in chat. Keep passages, chunks, and vectors out of chat.

## Regulation scoping

Apply a regulation filter before top-`k` on both the vector side (`where`) and BM25 side (`ids_permitidos`). A filter on only one side mixes search spaces in RRF. A filter after top-`k` can miss relevant articles outside the full-corpus top candidates.

`k` is the candidate budget. Filters that run after retrieval must use the explicit `fator_sobrebusca` multiplier.

Keep broad search when a regulation number is ambiguous or an inferred number is absent. When the model explicitly selects a missing regulation, return zero passages so the user gets an answer about the stated regulation.

## Passage truncation

`max_chars_trecho` caps long articles. Include the truncation notice in the passage. Prefer the last paragraph break within the limit so a regulation item is less likely to be cut mid-sentence.
