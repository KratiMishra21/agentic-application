import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import hashlib
from pypdf import PdfReader
from config import get_resume_full_path, CACHE_DIR

# OCR fallback for scanned (image-only) PDFs. Settings match the evaluation
# pipeline (backend/eval/screening/score_all_pairs.py): PyMuPDF render at 2x
# (144 DPI), Tesseract page segmentation mode 6.
OCR_ZOOM = 2
OCR_CONFIG = "--psm 6"
if os.getenv("TESSERACT_CMD"):
    try:
        import pytesseract as _pt
        _pt.pytesseract.tesseract_cmd = os.getenv("TESSERACT_CMD")
    except ImportError:
        pass

os.makedirs(CACHE_DIR, exist_ok=True)


def _cache_path(resume_path: str) -> str:
    """Generate a cache file path based on a hash of the resume path."""
    h = hashlib.md5(resume_path.encode("utf-8")).hexdigest()
    return os.path.join(CACHE_DIR, f"{h}.txt")


def extract_text_from_pdf(resume_path: str, use_cache: bool = True) -> str:
    """
    Extract text from a resume PDF.

    Args:
        resume_path: DB-style path, e.g. /uploads/resumes/123_johndoe.pdf
        use_cache: if True, read/write from resumes_cache to avoid re-parsing

    Returns:
        Extracted text as a string. Empty string if extraction fails.
    """
    cache_file = _cache_path(resume_path)

    if use_cache and os.path.exists(cache_file):
        with open(cache_file, "r", encoding="utf-8") as f:
            return f.read()

    full_path = get_resume_full_path(resume_path)

    if not os.path.exists(full_path):
        print(f"[extract_text] File not found: {full_path}")
        return ""

    text_parts = []
    try:
        reader = PdfReader(full_path)
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                text_parts.append(page_text)
    except Exception as e:
        print(f"[extract_text] Failed to read {full_path}: {e}")
        return ""

    full_text = "\n".join(text_parts).strip()

    if not full_text:
        # No text layer (scanned resume): fall back to OCR.
        full_text = _ocr_pdf(full_path)

    # Basic cleanup: collapse excessive whitespace
    full_text = "\n".join(line.strip() for line in full_text.splitlines() if line.strip())

    if use_cache and full_text:
        with open(cache_file, "w", encoding="utf-8") as f:
            f.write(full_text)

    return full_text


def _ocr_pdf(full_path: str) -> str:
    """OCR every page of an image-only PDF. Returns "" if OCR is unavailable or fails."""
    try:
        import fitz
        import pytesseract
        from PIL import Image
    except ImportError as e:
        print(f"[extract_text] OCR unavailable ({e}); scanned PDF cannot be read: {full_path}")
        return ""
    try:
        doc = fitz.open(full_path)
        parts = []
        for page in doc:
            pix = page.get_pixmap(matrix=fitz.Matrix(OCR_ZOOM, OCR_ZOOM), alpha=False)
            image = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            page_text = pytesseract.image_to_string(image, config=OCR_CONFIG)
            if page_text.strip():
                parts.append(page_text.strip())
        print(f"[extract_text] OCR fallback used for {os.path.basename(full_path)}")
        return "\n".join(parts).strip()
    except Exception as e:
        print(f"[extract_text] OCR failed for {full_path}: {e}")
        return ""


# ─── Quick test when run directly ───
if __name__ == "__main__":
    test_response = None
    try:
        from backend.config import supabase
        test_response = (
            supabase.table("candidates")
            .select("id, resume_path")
            .limit(1)
            .execute()
        )
    except Exception as e:
        print("Could not fetch candidate from Supabase:", e)

    if test_response and test_response.data:
        candidate = test_response.data[0]
        path = candidate.get("resume_path")
        print(f"Testing extraction for: {path}")
        text = extract_text_from_pdf(path)
        print(f"Extracted {len(text)} characters")
        print(text[:500])
    else:
        print("No candidate found to test with.")