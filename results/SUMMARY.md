# Screening evaluation summary

This report distinguishes the existing legacy evaluation from the exhaustive local resume/JD pair run. Neither is a human-labeled relevance evaluation.

## All-pairs run

| Metric | Value | n | Source |
|---|---:|---:|---|
| Resume/JD pairs | 3,270 | 327 resumes x 10 JDs | [scores_all_pairs.csv](./scores_all_pairs.csv) |
| Mean weighted max cosine | 0.280442 | 3,270 | [screening_summary.csv](./screening_summary.csv) |
| Mean uniform max cosine | 0.289070 | 3,270 | [screening_summary.csv](./screening_summary.csv) |
| Mean dense-only cosine | 0.221216 | 3,270 | [screening_summary.csv](./screening_summary.csv) |
| Mean mean-pooled cosine | 0.258540 | 3,270 | [screening_summary.csv](./screening_summary.csv) |
| Mean BM25 | 5.656253 | 3,270 | [screening_summary.csv](./screening_summary.csv) |
| Mean TF-IDF cosine | 0.023167 | 3,270 | [screening_summary.csv](./screening_summary.csv) |
| Mean keyword-match ratio | 0.064235 | 3,270 | [screening_summary.csv](./screening_summary.csv) |

The 20-pair production parity check passed **20/20** within `1e-6` (maximum absolute difference `0.000000478`). The runner verifies this on every run.

The 800-character corpus exclusion removed exactly two PDFs: `69efcd3ea7c34266.pdf` and `9de4f80b66f0c030.pdf`. The full 329-resume extraction record, including exclusions, is in [corpus_manifest.csv](./corpus_manifest.csv).

The final uncached batched run, including independent parity recomputation, completed in 115.549 seconds; the cache-hit run completed in 17.263 seconds. Per-stage timings are printed by the scorer.

## Legacy evaluation

The existing [backend/eval_results.csv](../backend/eval_results.csv) contains 327 previously evaluated candidate/job rows. Its weighted-score mean was 0.364869 and uniform-score mean was 0.392211. All 327 row identities match pairs in the new output; on those same identities, the corrected local scorer's weighted mean is 0.356650. The legacy CSV does not record enough JD/text extraction provenance to explain the remaining 0.008219 difference. The exhaustive 3,270-pair mean is lower because it also includes each resume's nine non-selected job pairs.

The earlier 0.035 all-pairs weighted mean was invalid: the scorer had accidentally substituted TF-IDF cosine for the production embedding cosine. The current score column uses production embeddings, chunking, cosine similarity, and section weights; the sampled parity check confirms this implementation.

## Runtime

The all-pairs run used `.venv\Scripts\python.exe`, Python 3.14.3. See [env.json](./env.json) for the environment snapshot; the scorer also prints the active interpreter and relevant package versions.

## Limitations

- The JDs are the local definitions in `backend/eval/screening/build_jds.py`; this is not a verified export of production Supabase jobs.
- No human relevance labels or adjudication data are available, so precision/recall, ranking quality, and shortlist quality are not measured.
- ASR/dialogue evaluation requires real recordings and transcripts. Telephony reliability and cost evaluation require production call logs and runtime credentials.
- Pooling and label generation have intentionally not been started.
