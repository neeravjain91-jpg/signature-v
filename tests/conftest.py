"""Shared pytest fixtures for synthetic signature PNGs and isolated test DBs."""

import os
import shutil
import tempfile
from pathlib import Path
from typing import Dict

import cv2
import numpy as np
import pytest

_TEMP_DB_DIR = None


def pytest_configure(config):
    """Ensure local pytest runs use an isolated temporary SQLite database."""
    global _TEMP_DB_DIR
    if not os.getenv("DATABASE_URL"):
        _TEMP_DB_DIR = tempfile.mkdtemp(prefix="vmake_pytest_db_")
        db_path = Path(_TEMP_DB_DIR) / "test_banking_system.db"
        os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"


def pytest_unconfigure(config):
    """Dispose SQLAlchemy engine and clean up temporary SQLite directory."""
    global _TEMP_DB_DIR
    if _TEMP_DB_DIR:
        try:
            from database.session import engine
            engine.dispose()
        except Exception:
            pass
        shutil.rmtree(_TEMP_DB_DIR, ignore_errors=True)
        _TEMP_DB_DIR = None


@pytest.fixture(scope="session", autouse=True)
def _ensure_seeded_test_database():
    """Seed schema & demo entities when running against an isolated SQLite test DB."""
    from database.session import DB_URL
    if DB_URL.startswith("sqlite"):
        from database.seed_demo_data import seed_database
        session = seed_database(DB_URL)
        session.close()


def create_synthetic_signature_png(path: Path, variant: str = "genuine_1") -> Path:
    """Create a deterministic synthetic grayscale signature PNG at ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img = np.ones((220, 480), dtype=np.uint8) * 255

    if variant.startswith("genuine"):
        idx = int(variant.split("_")[-1]) if "_" in variant and variant.split("_")[-1].isdigit() else 1
        shift = (idx - 1) * 4
        pts = np.array(
            [
                [60 + shift, 140],
                [110 + shift, 70],
                [160 + shift, 150],
                [220 + shift, 80],
                [290 + shift, 130],
                [380 + shift, 90],
            ],
            dtype=np.int32,
        )
        cv2.polylines(img, [pts], False, 15, thickness=4, lineType=cv2.LINE_AA)
        cv2.line(img, (50, 155 + shift // 2), (410, 145 + shift // 2), 20, thickness=3)
    else:
        for x in range(80, 400, 35):
            cv2.circle(img, (x, 110), 25, 10, thickness=5)
        cv2.rectangle(img, (70, 40), (410, 180), 10, thickness=5)

    cv2.imwrite(str(path), img)
    return path


@pytest.fixture
def synthetic_signatures(tmp_path: Path) -> Dict[str, Path]:
    """Provide temporary genuine and forged/impostor signature PNG paths."""
    return {
        "ref_1": create_synthetic_signature_png(tmp_path / "original_46_1.png", "genuine_1"),
        "ref_2": create_synthetic_signature_png(tmp_path / "original_46_2.png", "genuine_2"),
        "ref_3": create_synthetic_signature_png(tmp_path / "original_46_3.png", "genuine_3"),
        "query_genuine": create_synthetic_signature_png(tmp_path / "original_46_4.png", "genuine_4"),
        "forged": create_synthetic_signature_png(tmp_path / "forgeries_46_1.png", "forged_1"),
    }
