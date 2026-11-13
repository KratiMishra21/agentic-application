from __future__ import annotations

import csv
import hashlib
import json
import math
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import fitz
import numpy as np
from PIL import Image
from pypdf import PdfReader

try:
    import pytesseract
except ImportError:  # pragma: no cover - optional in minimal environments.
    pytesseract = None

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.eval.common.io import write_csv_rows
from backend.eval.screening.build_jds import JOBS
from backend.rag.embeddings import (
    DEFAULT_SECTION_WEIGHT,
    SECTION_WEIGHTS,
    _detect_section,
    chunk_resume_text,
    cosine_similarity,
    embed_text,
    embed_texts,
)

RESUME_DIRS = [
    REPO_ROOT / "backend" / "eval_resumes",
    REPO_ROOT / "public" / "uploads" / "resumes",
    REPO_ROOT / "backend" / "rag" / "resumes_cache",
]
JD_EXPORT_PATH = REPO_ROOT / "data" / "jds.json"
CACHE_DIR = REPO_ROOT / "backend" / "eval" / "results" / "cache"
TEXT_CACHE_DIR = CACHE_DIR / "text"
EMBEDDING_CACHE_DIR = CACHE_DIR / "embeddings"
RESULTS_DIR = REPO_ROOT / "results"
CORPUS_MANIFEST_PATH = RESULTS_DIR / "corpus_manifest.csv"
SCORES_PATH = RESULTS_DIR / "scores_all_pairs.csv"
SUMMARY_PATH = RESULTS_DIR / "screening_summary.csv"

STOPWORDS = {
    "the", "a", "an", "and", "or", "for", "of", "to", "in", "on", "with", "as", "at", "by",
    "from", "is", "are", "be", "this", "that", "their", "they", "them", "we", "you", "your",
    "our", "us", "if", "it", "its", "not", "no", "into", "than", "then", "about", "using",
    "like", "skills", "required", "experience", "work", "role", "roles", "team", "would", "could",
    "should", "also", "more", "most", "some", "have", "has", "had", "will", "can", "may", "who",
}
TOKEN_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9+.#/-]*")
BM25_K1 = 1.5
BM25_B = 0.75
EMBEDDING_CACHE_VERSION = "chromadb-default-batch-v3"


def ensure_job_export() -> list[dict[str, Any]]:
    JD_EXPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not JD_EXPORT_PATH.exists():
        JD_EXPORT_PATH.write_text(json.dumps(JOBS, indent=2), encoding="utf-8")
    with JD_EXPORT_PATH.open("r", encoding="utf-8") as handle:
        jobs = json.load(handle)
    if not isinstance(jobs, list):
        raise ValueError(f"Expected a list of jobs in {JD_EXPORT_PATH}")
    return jobs


def build_jd_text(job: dict[str, Any]) -> str:
    description = (job.get("description") or "").strip()
    keywords = (job.get("keywords") or "").strip()
    if keywords:
        description += f"\n\nKey skills required: {keywords}"
    return description.strip()


def find_resume_files() -> list[Path]:
    for base in RESUME_DIRS:
        if base.exists():
            pdfs = sorted(base.glob("*.pdf"))
            if pdfs:
                return pdfs
    return []


def extract_pdf_text(resume_path: Path) -> tuple[str, str]:
    TEXT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = TEXT_CACHE_DIR / f"{resume_path.stem}.txt"
    if cache_file.exists():
        text = cache_file.read_text(encoding="utf-8").strip()
        if text:
            return text, "cached"

    text_parts: list[str] = []
    try:
        reader = PdfReader(str(resume_path))
        text_parts = [page.extract_text() or "" for page in reader.pages]
        text = "\n".join(part for part in text_parts if part.strip()).strip()
        method = "native"
    except Exception:
        text = ""
        method = "native"

    if not text and pytesseract is not None:
        doc = fitz.open(str(resume_path))
        ocr_parts: list[str] = []
        for page_index in range(doc.page_count):
            page = doc[page_index]
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            image = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            page_text = pytesseract.image_to_string(image, config="--psm 6")
            if page_text.strip():
                ocr_parts.append(page_text.strip())
        text = "\n".join(ocr_parts).strip()
        method = "ocr" if text else "empty"

    text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
    cache_file.write_text(text, encoding="utf-8")
    return text, method


def load_resume_texts() -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, float]]:
    started = time.perf_counter()
    resume_rows: list[dict[str, Any]] = []
    manifest_rows: list[dict[str, Any]] = []
    for path in find_resume_files():
        extraction_started = time.perf_counter()
        text, method = extract_pdf_text(path)
        chars = len(text)
        excluded = chars < 800
        manifest_rows.append({
            "filename": path.name,
            "chars": chars,
            "method": method,
            "seconds": round(time.perf_counter() - extraction_started, 4),
            "excluded": str(excluded).lower(),
        })
        resume_rows.append({
            "resume_id": path.stem,
            "filename": path.name,
            "text": text,
            "excluded": excluded,
        })
    timings = {
        "resume_extraction": time.perf_counter() - started,
    }
    return resume_rows, manifest_rows, timings


def stable_digest(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _read_embedding_cache(
    path: Path,
    expected_hash: str,
) -> tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None]:
    if not path.exists():
        return None, None, None
    try:
        with np.load(path, allow_pickle=False) as cached:
            if str(cached["input_hash"].item()) != expected_hash:
                return None, None, None
            vectors = np.asarray(cached["vectors"], dtype=np.float64)
            sections = np.asarray(cached["sections"]).astype(str)
            dense = np.asarray(cached["dense"], dtype=np.float64)
            return vectors, sections, dense
    except (OSError, KeyError, ValueError):
        return None, None, None


def _write_embedding_cache(
    path: Path,
    input_hash: str,
    vectors: np.ndarray,
    sections: list[str],
    dense: np.ndarray,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path,
        input_hash=np.asarray(input_hash),
        vectors=np.asarray(vectors, dtype=np.float64),
        sections=np.asarray(sections, dtype=str),
        dense=np.asarray(dense, dtype=np.float64),
    )


def prepare_embeddings(
    resume_rows: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, int]:
    embedded_resumes: list[dict[str, Any]] = []
    pending_resumes: list[dict[str, Any]] = []
    resume_cache_hits = 0
    for resume in resume_rows:
        chunks = chunk_resume_text(resume["text"])
        sections = [_detect_section(chunk) for chunk in chunks]
        input_hash = stable_digest({
            "cache_version": EMBEDDING_CACHE_VERSION,
            "chunks": chunks,
            "dense_text": resume["text"][:4000],
        })
        cache_path = EMBEDDING_CACHE_DIR / "resumes" / f"{resume['resume_id']}.npz"
        vectors, cached_sections, dense = _read_embedding_cache(cache_path, input_hash)
        if (
            vectors is not None
            and cached_sections is not None
            and dense is not None
            and len(vectors) == len(chunks)
            and len(cached_sections) == len(chunks)
        ):
            embedded_resumes.append({
                **resume,
                "chunks": chunks,
                "vectors": vectors,
                "sections": cached_sections.tolist(),
                "dense": dense,
            })
            resume_cache_hits += 1
        else:
            pending_resumes.append({
                **resume,
                "chunks": chunks,
                "sections": sections,
                "cache_path": cache_path,
                "input_hash": input_hash,
            })

    embedded_jobs: list[dict[str, Any]] = []
    pending_jobs: list[dict[str, Any]] = []
    jd_cache_hits = 0
    for job in jobs:
        text = build_jd_text(job)
        if not text:
            raise ValueError(f"JD {job.get('id')} has no description or keywords")
        input_hash = stable_digest({
            "cache_version": EMBEDDING_CACHE_VERSION,
            "jd_id": job["id"],
            "text": text,
        })
        cache_path = EMBEDDING_CACHE_DIR / "jds" / f"{job['id']}.npz"
        vectors, _, _ = _read_embedding_cache(cache_path, input_hash)
        if vectors is not None and len(vectors) == 1:
            embedded_jobs.append({**job, "text": text, "embedding": vectors[0]})
            jd_cache_hits += 1
        else:
            pending_jobs.append({
                **job,
                "text": text,
                "cache_path": cache_path,
                "input_hash": input_hash,
            })

    if pending_resumes or pending_jobs:
        requests: list[str] = []
        resume_slices: list[tuple[int, int, int]] = []
        for resume in pending_resumes:
            chunk_start = len(requests)
            requests.extend(resume["chunks"])
            dense_index = len(requests)
            requests.append(resume["text"][:4000])
            resume_slices.append((chunk_start, len(requests) - 1, dense_index))
        jd_indices: list[int] = []
        for job in pending_jobs:
            jd_indices.append(len(requests))
            requests.append(job["text"])

        generated = np.asarray(embed_texts(requests), dtype=np.float64)
        if len(generated) != len(requests):
            raise RuntimeError(
                f"Embedding function returned {len(generated)} vectors for {len(requests)} inputs"
            )

        for resume, (chunk_start, dense_index, _) in zip(pending_resumes, resume_slices):
            vectors = generated[chunk_start:dense_index]
            dense = generated[dense_index]
            _write_embedding_cache(
                resume["cache_path"],
                resume["input_hash"],
                vectors,
                resume["sections"],
                dense,
            )
            embedded_resumes.append({
                **resume,
                "vectors": vectors,
                "dense": dense,
            })

        for job, vector_index in zip(pending_jobs, jd_indices):
            vector = generated[vector_index]
            _write_embedding_cache(
                job["cache_path"],
                job["input_hash"],
                vector.reshape(1, -1),
                ["jd"],
                np.empty((0,), dtype=np.float64),
            )
            embedded_jobs.append({**job, "embedding": vector})

    resume_order = {row["resume_id"]: i for i, row in enumerate(resume_rows)}
    job_order = {str(job["id"]): i for i, job in enumerate(jobs)}
    embedded_resumes.sort(key=lambda row: resume_order[row["resume_id"]])
    embedded_jobs.sort(key=lambda row: job_order[str(row["id"])])
    return embedded_resumes, embedded_jobs, resume_cache_hits, jd_cache_hits


def _cosine_matrix(query_vectors: np.ndarray, document_vectors: np.ndarray) -> np.ndarray:
    query_norms = np.linalg.norm(query_vectors, axis=1)
    document_norms = np.linalg.norm(document_vectors, axis=1)
    denominator = query_norms[:, None] * document_norms[None, :]
    similarities = np.zeros((len(query_vectors), len(document_vectors)), dtype=np.float64)
    nonzero = denominator > 0
    similarities[nonzero] = (query_vectors @ document_vectors.T)[nonzero] / denominator[nonzero]
    return similarities


def tokenize(text: str) -> list[str]:
    return [token for token in TOKEN_PATTERN.findall(text.lower()) if token not in STOPWORDS]


def bm25_scores(
    resume_rows: list[dict[str, Any]],
    jd_texts: list[str],
) -> np.ndarray:
    corpus = [tokenize(row["text"]) for row in resume_rows]
    if not corpus:
        return np.empty((len(jd_texts), 0), dtype=np.float64)

    doc_lengths = np.asarray([len(doc) for doc in corpus], dtype=np.float64)
    average_length = float(doc_lengths.mean()) if len(doc_lengths) else 0.0
    term_frequencies = [Counter(doc) for doc in corpus]
    document_frequencies: Counter[str] = Counter()
    for frequencies in term_frequencies:
        document_frequencies.update(frequencies.keys())

    idf: dict[str, float] = {}
    idf_values: list[float] = []
    n_docs = len(corpus)
    for term, frequency in document_frequencies.items():
        value = math.log(n_docs - frequency + 0.5) - math.log(frequency + 0.5)
        idf[term] = value
        idf_values.append(value)
    average_idf = sum(idf_values) / len(idf_values) if idf_values else 0.0
    epsilon = 0.25
    idf = {term: (value if value >= 0 else epsilon * average_idf) for term, value in idf.items()}

    scores = np.zeros((len(jd_texts), n_docs), dtype=np.float64)
    for query_index, jd_text in enumerate(jd_texts):
        query_terms = tokenize(jd_text)
        for document_index, frequencies in enumerate(term_frequencies):
            length_norm = (
                BM25_K1 * (1 - BM25_B + BM25_B * doc_lengths[document_index] / average_length)
                if average_length
                else 0.0
            )
            total = 0.0
            for term in query_terms:
                term_frequency = frequencies.get(term, 0)
                if term_frequency and term in idf:
                    total += idf[term] * (
                        term_frequency * (BM25_K1 + 1) / (term_frequency + length_norm)
                    )
            scores[query_index, document_index] = total
    return scores


def tfidf_cosine_score(text_a: str, text_b: str) -> float:
    tokens_a = tokenize(text_a)
    tokens_b = tokenize(text_b)
    if not tokens_a or not tokens_b:
        return 0.0
    counts_a = Counter(tokens_a)
    counts_b = Counter(tokens_b)
    vocabulary = counts_a.keys() | counts_b.keys()
    weights_a: dict[str, float] = {}
    weights_b: dict[str, float] = {}
    for term in vocabulary:
        document_frequency = int(term in counts_a) + int(term in counts_b)
        inverse_document_frequency = math.log(3 / (1 + document_frequency)) + 1
        if term in counts_a:
            weights_a[term] = counts_a[term] * inverse_document_frequency
        if term in counts_b:
            weights_b[term] = counts_b[term] * inverse_document_frequency
    dot_product = sum(weights_a.get(term, 0.0) * weights_b.get(term, 0.0) for term in vocabulary)
    norm_a = math.sqrt(sum(weight * weight for weight in weights_a.values()))
    norm_b = math.sqrt(sum(weight * weight for weight in weights_b.values()))
    return dot_product / (norm_a * norm_b) if norm_a and norm_b else 0.0


def score_keyword_match(resume_text: str, keywords: str) -> float:
    unique_keywords = list(dict.fromkeys(
        cleaned
        for item in re.split(r"[,;|]", keywords)
        if (cleaned := item.strip().lower())
    ))
    if not unique_keywords:
        return 0.0
    resume_lower = resume_text.lower()
    return sum(keyword in resume_lower for keyword in unique_keywords) / len(unique_keywords)


def verify_sampled_parity(
    dataset_rows: list[dict[str, Any]],
    embedded_resumes: list[dict[str, Any]],
    embedded_jobs: list[dict[str, Any]],
) -> tuple[int, int, float]:
    sample = random.Random(20261113).sample(dataset_rows, min(20, len(dataset_rows)))
    resume_by_id = {resume["resume_id"]: resume for resume in embedded_resumes}
    job_by_id = {str(job["id"]): job for job in embedded_jobs}
    fresh_resume_embeddings: dict[str, tuple[list[str], list[list[float]]]] = {}
    fresh_jd_embeddings: dict[str, list[float]] = {}
    passed = 0
    max_difference = 0.0
    for row in sample:
        resume = resume_by_id[row["resume_id"]]
        job = job_by_id[str(row["jd_id"])]
        if resume["resume_id"] not in fresh_resume_embeddings:
            chunks = chunk_resume_text(resume["text"])
            vectors = embed_texts(chunks)
            if len(chunks) != len(vectors):
                raise RuntimeError(
                    f"Production embed_texts returned {len(vectors)} vectors for "
                    f"{len(chunks)} chunks of {resume['resume_id']}"
                )
            fresh_resume_embeddings[resume["resume_id"]] = (chunks, vectors)
        if str(job["id"]) not in fresh_jd_embeddings:
            fresh_jd_embeddings[str(job["id"])] = embed_text(job["text"])
        chunks, vectors = fresh_resume_embeddings[resume["resume_id"]]
        jd_embedding = fresh_jd_embeddings[str(job["id"])]
        chunk_records = [
            {
                "document": chunk,
                "embedding": embedding,
                "metadata": {"section": _detect_section(chunk)},
            }
            for chunk, embedding in zip(chunks, vectors)
        ]
        reference_scores = [
            cosine_similarity(jd_embedding, record["embedding"])
            * SECTION_WEIGHTS.get(
                record["metadata"]["section"],
                DEFAULT_SECTION_WEIGHT,
            )
            for record in chunk_records
        ]
        reference_score = max(max(reference_scores, default=0.0), 0.0)
        difference = abs(float(row["m1_weighted_max_cosine"]) - reference_score)
        max_difference = max(max_difference, difference)
        passed += int(difference <= 1e-6)
    return passed, len(sample), max_difference


def write_screening_summary(dataset_rows: list[dict[str, Any]]) -> None:
    metrics = [
        "m1_weighted_max_cosine",
        "m2_uniform_max_cosine",
        "m3_dense_only",
        "m3_mean_pooled",
        "m4_bm25",
        "m5_tfidf_cosine",
        "m6_keyword_match",
    ]
    summary_rows: list[dict[str, Any]] = [
        {"metric": "n_rows", "value": len(dataset_rows)},
        {"metric": "job_count", "value": len({row["jd_id"] for row in dataset_rows})},
        {"metric": "resume_count", "value": len({row["resume_id"] for row in dataset_rows})},
    ]
    for metric in metrics:
        values = [float(row[metric]) for row in dataset_rows]
        summary_rows.extend([
            {"metric": f"{metric}_mean", "value": round(float(np.mean(values)), 6) if values else 0.0},
            {"metric": f"{metric}_median", "value": round(float(np.median(values)), 6) if values else 0.0},
            {"metric": f"{metric}_min", "value": round(min(values), 6) if values else 0.0},
            {"metric": f"{metric}_max", "value": round(max(values), 6) if values else 0.0},
        ])
    write_csv_rows(SUMMARY_PATH, ["metric", "value"], summary_rows)


def main() -> None:
    run_started = time.perf_counter()
    jobs = ensure_job_export()
    resume_rows, manifest_rows, timings = load_resume_texts()
    valid_resume_rows = [
        row for row in resume_rows
        if not row["excluded"] and row["text"].strip()
    ]

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    write_csv_rows(
        CORPUS_MANIFEST_PATH,
        ["filename", "chars", "method", "seconds", "excluded"],
        manifest_rows,
    )

    embedding_started = time.perf_counter()
    embedded_resumes, embedded_jobs, resume_cache_hits, jd_cache_hits = prepare_embeddings(
        valid_resume_rows,
        jobs,
    )
    timings["embedding_cache_and_generation"] = time.perf_counter() - embedding_started

    scoring_started = time.perf_counter()
    jd_vectors = np.vstack([job["embedding"] for job in embedded_jobs])
    all_chunk_vectors: list[np.ndarray] = []
    all_chunk_weights: list[float] = []
    chunk_ranges: list[tuple[int, int]] = []
    start = 0
    for resume in embedded_resumes:
        vectors = resume["vectors"]
        end = start + len(vectors)
        all_chunk_vectors.append(vectors)
        all_chunk_weights.extend(
            SECTION_WEIGHTS.get(section, DEFAULT_SECTION_WEIGHT)
            for section in resume["sections"]
        )
        chunk_ranges.append((start, end))
        start = end

    if all_chunk_vectors and start:
        chunk_matrix = np.vstack(all_chunk_vectors)
        cosine_matrix = _cosine_matrix(jd_vectors, chunk_matrix)
        weighted_matrix = cosine_matrix * np.asarray(all_chunk_weights, dtype=np.float64)[None, :]
    else:
        chunk_matrix = np.empty((0, jd_vectors.shape[1]), dtype=np.float64)
        cosine_matrix = np.empty((len(jobs), 0), dtype=np.float64)
        weighted_matrix = cosine_matrix

    dense_matrix = np.vstack([resume["dense"] for resume in embedded_resumes])
    dense_cosines = _cosine_matrix(jd_vectors, dense_matrix)
    mean_pooled_vectors: list[np.ndarray] = []
    for resume in embedded_resumes:
        if len(resume["vectors"]):
            mean_pooled_vectors.append(resume["vectors"].mean(axis=0))
        else:
            mean_pooled_vectors.append(np.zeros(jd_vectors.shape[1], dtype=np.float64))
    pooled_cosines = _cosine_matrix(jd_vectors, np.vstack(mean_pooled_vectors))

    jd_texts = [job["text"] for job in embedded_jobs]
    bm25_matrix = bm25_scores(valid_resume_rows, jd_texts)
    dataset_rows: list[dict[str, Any]] = []
    for resume_index, resume in enumerate(embedded_resumes):
        chunk_start, chunk_end = chunk_ranges[resume_index]
        for job_index, job in enumerate(embedded_jobs):
            if chunk_end > chunk_start:
                weighted_scores = weighted_matrix[job_index, chunk_start:chunk_end]
                uniform_scores = cosine_matrix[job_index, chunk_start:chunk_end]
                best_index = int(np.argmax(weighted_scores))
                weighted_score = float(weighted_scores[best_index])
                uniform_score = float(np.max(uniform_scores))
                best_section = resume["sections"][best_index]
            else:
                weighted_score = uniform_score = 0.0
                best_section = "unknown"
            dataset_rows.append({
                "resume_id": resume["resume_id"],
                "jd_id": job["id"],
                "m1_weighted_max_cosine": round(max(weighted_score, 0.0), 6),
                "m2_uniform_max_cosine": round(max(uniform_score, 0.0), 6),
                "m3_dense_only": round(max(float(dense_cosines[job_index, resume_index]), 0.0), 6),
                "m3_mean_pooled": round(max(float(pooled_cosines[job_index, resume_index]), 0.0), 6),
                "m4_bm25": round(float(bm25_matrix[job_index, resume_index]), 6),
                "m5_tfidf_cosine": round(tfidf_cosine_score(resume["text"], job["text"]), 6),
                "m6_keyword_match": round(score_keyword_match(resume["text"], job.get("keywords", "")), 6),
                "best_section": best_section,
                "n_chunks": len(resume["chunks"]),
                "used_fallback_chunker": str(len(resume["chunks"]) <= 1).lower(),
                "jd_title": job.get("title", ""),
                "resume_filename": resume["filename"],
            })
    timings["matrix_scoring_and_baselines"] = time.perf_counter() - scoring_started

    parity_started = time.perf_counter()
    parity_passed, parity_count, parity_max_difference = verify_sampled_parity(
        dataset_rows,
        embedded_resumes,
        embedded_jobs,
    )
    timings["sampled_production_parity"] = time.perf_counter() - parity_started
    print(
        f"Production cosine parity: {parity_passed}/{parity_count} within 1e-6; "
        f"max_abs_difference={parity_max_difference:.9f}"
    )
    if parity_passed != parity_count:
        raise RuntimeError(
            f"Weighted cosine parity failed: {parity_passed}/{parity_count} samples matched"
        )

    output_started = time.perf_counter()
    fieldnames = [
        "resume_id",
        "jd_id",
        "m1_weighted_max_cosine",
        "m2_uniform_max_cosine",
        "m3_dense_only",
        "m3_mean_pooled",
        "m4_bm25",
        "m5_tfidf_cosine",
        "m6_keyword_match",
        "best_section",
        "n_chunks",
        "used_fallback_chunker",
        "jd_title",
        "resume_filename",
    ]
    write_csv_rows(SCORES_PATH, fieldnames, dataset_rows)
    write_screening_summary(dataset_rows)
    timings["output_writes"] = time.perf_counter() - output_started

    print(f"Python: {sys.executable} ({sys.version.split()[0]})")
    try:
        import importlib.metadata

        for package in (
            "numpy",
            "chromadb",
            "onnxruntime",
            "pypdf",
            "PyMuPDF",
            "pytesseract",
            "Pillow",
            "python-dotenv",
        ):
            try:
                print(f"Package {package}: {importlib.metadata.version(package)}")
            except importlib.metadata.PackageNotFoundError:
                print(f"Package {package}: not installed")
    except ImportError:
        print("Package versions unavailable")
    print(
        f"Corpus: {len(valid_resume_rows)} included / {len(resume_rows)} total resumes; "
        f"{len(jobs)} JDs; {len(dataset_rows)} pairs"
    )
    print(
        f"Embedding cache: resumes {resume_cache_hits}/{len(embedded_resumes)} hits; "
        f"JDs {jd_cache_hits}/{len(embedded_jobs)} hits"
    )
    for stage, duration in timings.items():
        print(f"Timing {stage}: {duration:.3f}s")
    print(f"Timing total: {time.perf_counter() - run_started:.3f}s")
    print(f"Wrote {len(dataset_rows)} pair scores to {SCORES_PATH}")
    print(f"Wrote {len(manifest_rows)} rows to {CORPUS_MANIFEST_PATH}")
    print(f"Wrote aggregate metrics to {SUMMARY_PATH}")


if __name__ == "__main__":
    main()
