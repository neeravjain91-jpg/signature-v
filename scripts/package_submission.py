"""
SIGNATURE VMAKE — Automated Submission Packaging & Verification Script.

Creates dist/SignatureVMake_Submission.zip adhering to:
- Strict maximum file size limit: <= 99,000,000 bytes
- Inclusion of source code, web UI, tests, docs, manifests, and approved production models
- Exclusion of .git, virtual environments (.venv/venv/env), SQLite DBs, raw image data, and legacy checkpoints
- Full ZIP verification, SHA-256 generation, and extraction smoke testing.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import zipfile
from pathlib import Path
from typing import Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MAX_SIZE_BYTES = 99_000_000

CORE_DIRS = [
    "api",
    "database",
    "docs",
    "ml",
    "scripts",
    "services",
    "tests",
    "web",
]

ROOT_FILES = [
    "README.md",
    "SUBMISSION_MANIFEST.json",
    "requirements.txt",
    "pytest.ini",
    "alembic.ini",
    "docker-compose.yml",
    "Dockerfile",
    "index.html",
    ".gitignore",
    "SIGNATURE_VMAKE_IMPLEMENTATION_CHANGELOG.md",
    "SIGNATURE_VMAKE_REGRESSION_REPORT.md",
    "SIGNATURE_VMAKE_TECHNOLOGY_COMPLIANCE.md",
]

PRODUCTION_MODELS = {
    "transformer_signature_model.pt",
    "classical_random_forest_model.joblib",
    "classical_svm_model.joblib",
    "classical_logistic_model.joblib",
    "classical_features_cache.joblib",
}

IGNORED_DIR_NAMES = {
    "__pycache__",
    ".pytest_cache",
    ".git",
    ".venv",
    "venv",
    "env",
    "htmlcov",
}

IGNORED_SUFFIXES = (".pyc", ".pyo", ".pyd", ".db", ".sqlite3", ".log")
IGNORED_EXACT_NAMES = {".coverage", "Thumbs.db", ".DS_Store"}


def calculate_sha256(file_path: Path) -> str:
    """Computes hex SHA-256 digest of a file."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def _ignore_patterns(_path: str, names: list[str]) -> list[str]:
    ignored: list[str] = []
    for name in names:
        if name in IGNORED_DIR_NAMES or name in IGNORED_EXACT_NAMES or name.endswith(IGNORED_SUFFIXES):
            ignored.append(name)
    return ignored


def package_submission(
    project_root: Optional[Path] = None,
    max_size_bytes: int = DEFAULT_MAX_SIZE_BYTES,
    keep_staging: bool = False,
) -> Tuple[Path, int, str]:
    """
    Packages the project into <project_root>/dist/SignatureVMake_Submission.zip,
    validates size limits, writes SUBMISSION_CHECKSUMS.txt, and smoke-tests extraction.
    """
    root = Path(project_root) if project_root is not None else PROJECT_ROOT
    dist_dir = root / "dist"
    staging_dir = dist_dir / "SignatureVMake_Submission"
    smoke_dir = dist_dir / "smoke_test"
    zip_path = dist_dir / "SignatureVMake_Submission.zip"
    checksum_file = dist_dir / "SUBMISSION_CHECKSUMS.txt"

    for cleanup_dir in (staging_dir, smoke_dir):
        if cleanup_dir.exists():
            shutil.rmtree(cleanup_dir)
    if zip_path.exists():
        zip_path.unlink()
    dist_dir.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    try:
        for rel_file in ROOT_FILES:
            src = root / rel_file
            if src.exists() and src.is_file():
                shutil.copy2(src, staging_dir / rel_file)

        for rel_dir in CORE_DIRS:
            src = root / rel_dir
            if src.exists() and src.is_dir():
                shutil.copytree(src, staging_dir / rel_dir, ignore=_ignore_patterns)

        data_staging = staging_dir / "data"
        data_staging.mkdir(parents=True, exist_ok=True)
        for sub in ("metadata", "pairs"):
            src_sub = root / "data" / sub
            if src_sub.exists():
                shutil.copytree(src_sub, data_staging / sub, ignore=_ignore_patterns)

        (data_staging / "vault" / "signatures" / "enrolled").mkdir(parents=True, exist_ok=True)
        (data_staging / "vault" / "signatures" / "submissions").mkdir(parents=True, exist_ok=True)
        with open(data_staging / "vault" / "README.md", "w", encoding="utf-8") as f:
            f.write("# Signature Vault\nRuntime signature storage directory initialized.\n")

        art_staging = staging_dir / "artifacts"
        art_staging.mkdir(parents=True, exist_ok=True)
        for sub in ("cross_validation", "evaluation"):
            src_sub = root / "artifacts" / sub
            if src_sub.exists():
                shutil.copytree(src_sub, art_staging / sub, ignore=_ignore_patterns)

        models_staging = art_staging / "models"
        models_staging.mkdir(parents=True, exist_ok=True)
        src_models = root / "artifacts" / "models"
        if src_models.exists():
            for item in src_models.iterdir():
                if not item.is_file():
                    continue
                if item.suffix.lower() == ".json" or item.name in PRODUCTION_MODELS:
                    shutil.copy2(item, models_staging / item.name)

        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zipf:
            for walk_root, _dirs, files in os.walk(staging_dir):
                for file in files:
                    full_path = Path(walk_root) / file
                    zipf.write(full_path, full_path.relative_to(staging_dir))

        final_size_bytes = zip_path.stat().st_size
        final_size_mb = final_size_bytes / (1024 * 1024)
        sha256_hash = calculate_sha256(zip_path)

        if final_size_bytes > max_size_bytes:
            raise ValueError(
                f"Final ZIP size {final_size_bytes} bytes exceeds {max_size_bytes} bytes limit."
            )

        with open(checksum_file, "w", encoding="utf-8") as f:
            f.write("Archive: SignatureVMake_Submission.zip\n")
            f.write(f"Bytes: {final_size_bytes}\n")
            f.write(f"Size_MB: {final_size_mb:.2f}\n")
            f.write(f"SHA-256: {sha256_hash}\n")
            f.write(f"Max_Cap_Bytes: {max_size_bytes}\n")
            f.write("Compliance: PASS\n")
            f.write(f"Timestamp: {zip_path.stat().st_mtime}\n")

        smoke_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zipf:
            zipf.extractall(smoke_dir)

        return zip_path, final_size_bytes, sha256_hash
    finally:
        if not keep_staging:
            for cleanup_dir in (staging_dir, smoke_dir):
                if cleanup_dir.exists():
                    shutil.rmtree(cleanup_dir, ignore_errors=True)


if __name__ == "__main__":
    archive_path, size_bytes, digest = package_submission()
    print(f"Archive: {archive_path} ({size_bytes:,} bytes, SHA-256: {digest})")
