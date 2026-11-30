# BCB Regulatory Copilot
## Hybrid retrieval, citation validation, and human approval

**Marcos Júlio Cabral Netto**

The project tests whether a small Portuguese retrieval system can find the right article in a curated BCB corpus and check that the answer cites a retrieved article. In the recorded ablation on 32 questions, the final retrieval configuration reached **0.844 recall@5** and **0.694 mean reciprocal rank (MRR)**.

## Methods

The configured corpus includes 22 regulations on cybersecurity, cloud computing, service continuity, and operational risk, including six revoked regulations. The project recorded 344 articles. Ingestion retains article boundaries, identifiers, and status evidence. A SQLite catalog supports exact regulation and validity queries. Sparse BM25 and dense multilingual MiniLM candidate lists are combined by reciprocal rank fusion, then a FlashRank cross-encoder reranks the combined candidates. When a question names a regulation unambiguously, retrieval can scope candidates to that regulation.

The recorded ablation compared retrieval modes with the same 32 questions and evaluated the first five results. Recall@5 records whether at least one annotated relevant article appeared in those five results. MRR summarizes the reciprocal rank of the first relevant result. The runtime and benchmark use Portuguese regulatory text and questions. [Corpus configuration](config/corpus.toml) · [Ablation protocol and results](evals/ablacao.md)

## Results

| Retrieval configuration | Recall@5 | MRR |
|---|---:|---:|
| Vector search | 0.625 | 0.511 |
| Vector and BM25 with reciprocal rank fusion | 0.781 | 0.569 |
| Hybrid with reranking | 0.844 | 0.673 |
| Hybrid with reranking and regulation scoping | 0.844 | 0.694 |

The parameter sweep shows a latency tradeoff. Increasing the candidate width from 30 to 150 retrieved one additional question in the first five results, while the recorded time per question rose from 6.2 to 33.8 seconds in that sweep. Reranker scores compressed near the top even with the selected model. A tie-break based on the fusion rank reduced MRR and yielded no recall gain. [Parameter sweep](evals/varredura.md) · [Reranker analysis](evals/ablacao.md)

## Operational evaluation

The system checks citation presence against the retrieved excerpts and can return a fallback if the citation fails validation. It separates a proposed mock CRM write from the actual write through a human approval step. Strict tool schemas, a bounded LangGraph loop, and idempotency keys constrain that execution path. The governance layer checks recorded configuration and controls against the implementation.

A separate archived deterministic evaluation at commit `8dcbdc4` recorded zero failures in tool contracts, registered-tool consistency, context-budget checks, the read tools, and citation-in-context checks. The archived run did not measure end-to-end citation faithfulness or tool-error rate. Those metrics require a separate provider/corpus-backed evaluation. [Archived evaluation](evals/relatorio.md) · [Governance controls](docs/GOVERNANCA_IA.md)

## Limits

The retrieval measurements are specific to the curated corpus, the Portuguese question set, and the recorded environment. Citation presence establishes that the article was retrieved. Legal interpretation and whether the answer correctly applies a provision require separate review. The workflow demonstrates a mock CRM and provides infrastructure templates. Deployment, certification, financial savings, and operation on live customer data require separate evidence.
