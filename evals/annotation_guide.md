# M1 Golden Set Annotation Guide — MinhaVez

This rubric governs manual annotation of the **M1 Golden Set** (~100 real Official Gazette acts) before measuring the initial baseline and setting CI regression tolerances.

---

## 1. Privacy & Git Hygiene (LGPD)

- Store real sampled DOU extracts and intermediate annotation worksheets strictly under gitignored `data/processed/` (e.g., `data/processed/m1_candidates.jsonl`).
- **Never commit raw personal candidate lists or real DOU dumps** into Git unless explicitly anonymized or governed by an approved retention decision.
- Offline CI smoke tests (`evals/golden_set/smoke_examples.json`) remain strictly synthetic (`synthetic: true`).

---

## 2. Stratified Sampling Priorities

Generate local candidate batches using:

```bash
uv run --no-sync python -m minhavez.cli sample-m1 --raw-dir data/raw --out data/processed/m1_candidates.jsonl --count 100
```

The sampler prioritizes hard cases in this order:
1. `retificacao` and `tornar_sem_efeito`
2. `desistencia`
3. Acts carrying `contains_html_table`, `long_candidate_list`, or `multi_track_headers`
4. Clear `relevant` `nomeacao` / `convocacao` acts
5. Borderline `needs_llm_triage` segments (to measure false-positive vs. recall trade-offs)

---

## 3. Per-Field Annotation Rules (`ActExtraction` `v1.0.0`)

1. **`tipo_ato`:** Strictly one of `nomeacao`, `convocacao`, `retificacao`, `tornar_sem_efeito`, `desistencia`, `outro`.
   - Use `outro` for commission-only appointments (`cargo em comissão`, `FCE`, `CCE`, `DAS`) unrelated to competitive civil-service exam queues.
2. **`orgao`:** Full publishing agency/ministry/autarchy name as stated in the act header or body.
3. **`concurso_ref`:** Notice (`Edital nº .../YYYY`) or official exam reference when present; `null` if omitted (never guess).
4. **`cargo`:** Include role title plus specialty and locality when stated (e.g., `Analista de Sistemas - Brasília/DF`).
5. **`pessoas[]` (Prioritize Recall!):**
   - Extract **every** candidate named in the act.
   - `nome`: verbatim full name (preserving Portuguese accents/particles; normalization happens at evaluation/matching time).
   - `classificacao`: positive integer when explicitly stated, else `null`.
   - `tipo_vaga`: strictly `ampla`, `PcD`, or `cotas`.
6. **`ato_referenciado`:** Mandatory whenever `tipo_ato` is `retificacao` or `tornar_sem_efeito` (include Portaria number and publication date).
7. **`trecho_fonte`:** Exact verbatim substring from `raw_excerpt` grounding the extracted facts.
8. **Dual Review:** Every hard case (`retificacao`, `tornar_sem_efeito`, broken table, multi-track) requires second-pass review before freezing Golden Set v0.
