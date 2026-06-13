# Shared image for both services. Pick the app via the start command.
FROM python:3.12-slim

WORKDIR /app

# System deps for PyMuPDF / Pillow are bundled in their wheels; nothing extra
# needed on slim for the common case.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pyproject.toml .
COPY src ./src
COPY scripts ./scripts
RUN pip install --no-cache-dir -e .

ENV INFER_EFS_ROOT=/mnt/infer-files

# Default to the file service; override `command` for the inference api.
EXPOSE 8080
CMD ["uvicorn", "infer_files.file_service.app:app", "--host", "0.0.0.0", "--port", "8080"]
