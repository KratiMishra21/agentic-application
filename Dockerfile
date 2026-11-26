# HireMind backend (FastAPI) for Hugging Face Spaces (Docker SDK, free CPU tier).
# The website (Next.js) is deployed separately on Vercel and is not part of this image.
FROM python:3.12-slim

# Tesseract for OCR of scanned resumes.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

# Hugging Face Spaces runs the container as user 1000.
RUN useradd -m -u 1000 user

WORKDIR /app
COPY backend/requirements-deploy.txt /app/requirements-deploy.txt
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r /app/requirements-deploy.txt

COPY --chown=user backend/ /app/backend/
RUN mkdir -p /app/public/audio/calls && chown -R user:user /app

USER user
ENV HOME=/home/user \
    PYTHONUNBUFFERED=1 \
    PROJECT_ROOT=/app \
    TESSERACT_CMD=/usr/bin/tesseract

WORKDIR /app/backend
EXPOSE 7860

# Create the fixed call prompts (opening, closing, ...) if missing, then start the server.
# Hugging Face Spaces expects port 7860; other hosts can set PORT.
CMD ["sh", "-c", "python -c 'from calls.voice import generate_static_audio; generate_static_audio()' || true; exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-7860}"]
