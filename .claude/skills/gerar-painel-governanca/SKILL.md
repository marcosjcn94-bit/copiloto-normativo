---
name: gerar-painel-governanca
description: Regenerate governanca-out/painel.html and governanca-out/inventario.json from the system record, code, and latest evaluation. Check coherence before committing. Use after changing the record, its referenced parameters, or evaluation outputs.
---

# Generate the governance dashboard

`governanca/exportador.py` provides the implementation. Use this procedure after changing `config/governanca.yaml`, a referenced `[grafo]`, `[llm]`, or `[evals]` setting, or the results of `evals/rodar.py --todas`. Regenerate before committing those changes.

```bash
# 1. Check the system record. Resolve discrepancies before export.
.venv/Scripts/python.exe -c "
from copiloto.governanca.coerencia import verificar
divergencias = verificar()
print('coherent' if not divergencias else divergencias)
"

# 2. Generate both artifacts from the same payload.
.venv/Scripts/python.exe -m copiloto.governanca.exportador

# 3. Confirm that the HTML has no external dependencies.
grep -E "cdn\.|https://|http://|<script" governanca-out/painel.html && echo "FAIL: external reference" || echo "OK: offline"
```

## Demonstrate mismatch detection

After generating the dashboard, change `max_passos` in `config/parametros.toml` to a value other than 8 and run:

```bash
.venv/Scripts/python.exe -m pytest tests/test_coerencia.py::test_ficha_atual_e_coerente_com_o_codigo
```

Observe the expected failure. Restore the original value, repeat the command, and confirm it passes. This is the phase 9 reproduction check.

Treat both generated files as derived evidence. Update them with the exporter after the latest evaluation and preserve the actual evaluation numbers.
