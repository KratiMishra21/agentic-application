# Screening evaluation runbook

The local all-pairs scorer evaluates the resume PDFs under `backend/eval_resumes` against the local JDs defined in `backend/eval/screening/build_jds.py`. It uses the production embedding and chunking functions, stores chunk and JD embeddings as `.npz` caches, and computes pairwise cosine scores with matrix operations.

## Run

From the repository root, use the production Python 3.14 environment:

```powershell
.\.venv\Scripts\python.exe backend\eval\screening\score_all_pairs.py
```

The run writes:

- `results/scores_all_pairs.csv` — one row per included resume/JD pair.
- `results/screening_summary.csv` — aggregate means, medians, minima, and maxima.
- `results/corpus_manifest.csv` — text length, extraction method, extraction time, and exclusion status for every PDF.
- `backend/eval/results/cache/embeddings/resumes/*.npz` — per-resume chunk/dense vectors.
- `backend/eval/results/cache/embeddings/jds/*.npz` — per-JD vectors.

The scorer prints the interpreter, relevant package versions, cache-hit counts, per-stage timings, and a seeded 20-pair production parity check. A parity mismatch fails the run.

## Current verified run

- Python: 3.14.3 from `.venv\Scripts\python.exe`.
- Inputs: 329 resume PDFs and 10 local JDs.
- Corpus: 327 included resumes; the 800-character rule excludes `69efcd3ea7c34266.pdf` and `9de4f80b66f0c030.pdf`.
- Output: 3,270 resume/JD pairs.
- Production parity: 20/20 within `1e-6`, maximum absolute difference `0.000000478`.
- Uncached batched run including independent parity recomputation: 115.549 seconds; cache-hit run: 17.263 seconds.
- Detailed metrics: [SUMMARY.md](./SUMMARY.md).

## Interpretation and limitations

- The previous 0.035 weighted mean was from an incorrect TF-IDF substitution, not production cosine. The corrected all-pairs mean is 0.280442. For the 327 row identities shared with the legacy CSV, the corrected local scorer's mean is 0.356650 versus the legacy 0.364869; the legacy file does not record enough JD/text-extraction provenance to explain the remaining difference. The exhaustive mean is lower because it includes all 10 JD pairings per resume.
- The JDs are local definitions, not a verified production Supabase export.
- No human labels or adjudication data are present; ranking/shortlist quality metrics remain unmeasured. Pooling is intentionally not started.
- ASR, telephony reliability, and call-cost evaluation require live recordings, transcripts, credentials, and runtime logs.
