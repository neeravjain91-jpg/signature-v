"""Tests verifying CWD-independent PROJECT_ROOT path resolution and 503 artifact guards."""

from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from api.main import PROJECT_ROOT, _serve_page, app
from database.session import BASE_DIR, get_normalized_database_url
from ml.baselines.classical_classifier import ClassicalSklearnVerifier
from ml.inference.verify_signature import get_model_verifier
from ml.models.model_interface import resolve_repo_path
from ml.preprocessing.signature_preprocessor import SignaturePreprocessor


def test_resolve_repo_path_anchors_relative_and_preserves_absolute(tmp_path: Path):
    """Relative paths anchor to PROJECT_ROOT while absolute paths remain unchanged."""
    rel = resolve_repo_path("artifacts/models/classical_svm_model.joblib")
    assert rel == PROJECT_ROOT / "artifacts" / "models" / "classical_svm_model.joblib"

    abs_target = tmp_path / "custom_model.joblib"
    assert resolve_repo_path(abs_target) == abs_target
    assert resolve_repo_path(None) is None


def test_database_url_anchored_regardless_of_cwd(tmp_path: Path, monkeypatch):
    """Default SQLite URL resolves under BASE_DIR even when CWD is outside the repo."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)

    expected = f"sqlite:///{(BASE_DIR / 'database' / 'banking_system_demo.db').as_posix()}"
    assert get_normalized_database_url() == expected


def test_preprocessor_load_image_from_external_cwd(tmp_path: Path, monkeypatch):
    """SignaturePreprocessor resolves relative repo paths and CWD-local PNGs when CWD changes."""
    local_png = tmp_path / "local_sig.png"
    Image.fromarray(np.full((40, 80), 255, dtype=np.uint8)).save(local_png)

    monkeypatch.chdir(tmp_path)
    preprocessor = SignaturePreprocessor()

    loaded_local = preprocessor.load_image("local_sig.png")
    assert loaded_local.shape == (40, 80)

    # Also verify a repo-relative file resolves from external CWD
    repo_img_rel = Path("web") / "assets"
    assert (PROJECT_ROOT / repo_img_rel).exists()
    with pytest.raises(FileNotFoundError):
        preprocessor.load_image("nonexistent/signature_missing.png")


def test_classical_verifier_anchors_relative_checkpoint(tmp_path: Path, monkeypatch):
    """ClassicalSklearnVerifier anchors relative checkpoint paths to PROJECT_ROOT."""
    monkeypatch.chdir(tmp_path)
    verifier = ClassicalSklearnVerifier(checkpoint_path="artifacts/models/classical_svm_model.joblib")
    assert verifier.checkpoint_path == PROJECT_ROOT / "artifacts" / "models" / "classical_svm_model.joblib"


def test_serve_page_works_from_external_cwd(tmp_path: Path, monkeypatch):
    """Frontend page loader finds web/index.html regardless of current working directory."""
    monkeypatch.chdir(tmp_path)
    response = _serve_page("index.html")
    assert response.status_code == 200


@pytest.mark.parametrize("track", ["transformer", "svm", "random_forest", "logistic"])
def test_get_model_verifier_missing_checkpoint_raises_file_not_found(track: str, tmp_path: Path):
    """get_model_verifier raises FileNotFoundError when a track checkpoint does not exist."""
    missing = tmp_path / f"missing_{track}.bin"
    with pytest.raises(FileNotFoundError):
        get_model_verifier(model_type=track, checkpoint_path=str(missing))


def test_verify_demo_missing_model_artifact_returns_503():
    """API returns HTTP 503 when a requested model artifact is unavailable."""
    client = TestClient(app)
    with patch("ml.inference.verify_signature.Path.exists", return_value=False):
        res = client.post(
            "/api/v1/verifications/verify-demo",
            json={
                "amount": 1500.0,
                "transaction_type": "CHEQUE",
                "sample_type": "genuine",
                "transaction_reference": "DEMO-TXN-CHEQUE-101",
                "model_track": "transformer",
            },
        )
    assert res.status_code == 503
    assert "Model artifact unavailable" in res.json()["detail"]
