"""
Unit tests for evidence artifact export and submission packaging scripts.
"""

import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.export_evidence_artifacts import PROJECT_ROOT, export_evidence
from scripts.package_submission import calculate_sha256, package_submission


def _seed_synthetic_project(root: Path) -> None:
    """Creates a minimal project tree in tmp_path for isolated script tests."""
    eval_dir = root / "artifacts" / "evaluation"
    models_dir = root / "artifacts" / "models"
    meta_dir = root / "data" / "metadata"
    eval_dir.mkdir(parents=True, exist_ok=True)
    models_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)

    vmake_eval = {
        "evaluation_dataset": "Synthetic Cohort",
        "test_pairs_count": 40,
        "protocol": "Synthetic Disjoint",
        "Track_A_Random_Forest": {
            "accuracy": 0.9125,
            "auc_roc": 0.955,
            "eer": 0.085,
            "far": 0.10,
            "frr": 0.07,
            "f1_score": 0.91,
            "average_latency_ms": 3.21,
            "model_size_mb": 2.39,
            "threshold_used": 0.4321,
        },
        "Track_B_Vision_Transformer": {
            "accuracy": 0.725,
            "auc_roc": 0.81,
            "eer": 0.22,
            "far": 0.30,
            "frr": 0.14,
            "f1_score": 0.74,
            "average_latency_ms": 28.5,
            "model_size_mb": 21.73,
            "threshold_used": 0.7313,
        },
        "Track_A_Classical_Sklearn": {
            "accuracy": 0.80,
            "auc_roc": 0.86,
            "eer": 0.18,
            "far": 0.22,
            "frr": 0.14,
            "f1_score": 0.81,
            "average_latency_ms": 0.25,
            "model_size_mb": 1.90,
            "threshold_used": 0.3636,
        },
        "Track_A_Logistic_Regression": {
            "accuracy": 0.825,
            "auc_roc": 0.89,
            "eer": 0.16,
            "far": 0.20,
            "frr": 0.12,
            "f1_score": 0.83,
            "average_latency_ms": 0.15,
            "model_size_mb": 0.02,
            "threshold_used": 0.2015,
        },
    }
    (eval_dir / "vmake_test_evaluation.json").write_text(json.dumps(vmake_eval), encoding="utf-8")

    for fname, eer, thresh in [
        ("classical_random_forest_metrics.json", 0.1717, 0.4321),
        ("transformer_metrics.json", 0.2450, 0.7313),
        ("classical_svm_metrics.json", 0.2942, 0.3636),
        ("classical_logistic_metrics.json", 0.2433, 0.2015),
    ]:
        (models_dir / fname).write_text(
            json.dumps({"eer": eer, "calibrated_threshold": thresh}),
            encoding="utf-8",
        )

    (meta_dir / "split_manifest.json").write_text(
        json.dumps({"split_methodology": "writer_independent"}),
        encoding="utf-8",
    )


def test_export_evidence_derives_metrics_dynamically_from_source(tmp_path, monkeypatch):
    _seed_synthetic_project(tmp_path)
    external_cwd = tmp_path / "external_dir"
    external_cwd.mkdir()
    monkeypatch.chdir(external_cwd)

    outputs = export_evidence(project_root=tmp_path)
    assert set(outputs.keys()) == {"metrics", "threshold_selection", "split_manifest", "run_metadata"}
    for p in outputs.values():
        assert p.exists()

    metrics = json.loads(outputs["metrics"].read_text(encoding="utf-8"))
    assert metrics["dataset"] == "Synthetic Cohort"
    assert metrics["test_pairs_count"] == 40
    rf = metrics["models"]["Track_A_Random_Forest"]
    assert rf["accuracy"] == pytest.approx(0.9125)
    assert rf["tar"] == pytest.approx(0.93)
    lr = metrics["models"]["Track_A_Logistic_Regression"]
    assert lr["auc_roc"] == pytest.approx(0.89)
    assert lr["average_latency_ms"] == pytest.approx(0.15)

    thresholds = json.loads(outputs["threshold_selection"].read_text(encoding="utf-8"))
    assert thresholds["selected_thresholds"]["Track_A_Random_Forest"]["validation_eer"] == pytest.approx(0.1717)
    assert thresholds["selected_thresholds"]["Track_B_Vision_Transformer"]["validation_eer"] == pytest.approx(0.245)


def test_export_evidence_missing_source_raises(tmp_path):
    with pytest.raises(FileNotFoundError, match="Source evaluation artifact not found"):
        export_evidence(project_root=tmp_path)


def test_package_submission_excludes_junk_and_enforces_size_limit(tmp_path):
    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "main.py").write_text("app = None\n", encoding="utf-8")
    (tmp_path / "api" / "local.db").write_text("sqlite-junk", encoding="utf-8")
    (tmp_path / "api" / "__pycache__").mkdir()
    (tmp_path / "api" / "__pycache__" / "main.cpython-311.pyc").write_bytes(b"pyc")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "secret.txt").write_text("do-not-package", encoding="utf-8")
    (tmp_path / "data" / "raw" / "signatures").mkdir(parents=True)
    (tmp_path / "data" / "raw" / "signatures" / "img.png").write_bytes(b"raw")
    (tmp_path / "artifacts" / "models").mkdir(parents=True)
    (tmp_path / "artifacts" / "models" / "classical_logistic_model.joblib").write_bytes(b"ok")
    (tmp_path / "artifacts" / "models" / "best_siamese_model.pt").write_bytes(b"legacy-heavy")
    (tmp_path / "README.md").write_text("# Test\n", encoding="utf-8")

    zip_path, size_bytes, sha256_hex = package_submission(project_root=tmp_path)
    assert zip_path.exists()
    assert size_bytes == zip_path.stat().st_size
    assert sha256_hex == calculate_sha256(zip_path)
    assert not (tmp_path / "dist" / "SignatureVMake_Submission").exists()
    assert not (tmp_path / "dist" / "smoke_test").exists()
    assert (tmp_path / "dist" / "SUBMISSION_CHECKSUMS.txt").exists()

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
    assert "api/main.py" in names
    assert "README.md" in names
    assert "artifacts/models/classical_logistic_model.joblib" in names
    assert "api/local.db" not in names
    assert "api/__pycache__/main.cpython-311.pyc" not in names
    assert ".venv/secret.txt" not in names
    assert "data/raw/signatures/img.png" not in names
    assert "artifacts/models/best_siamese_model.pt" not in names

    with pytest.raises(ValueError, match="exceeds 10 bytes limit"):
        package_submission(project_root=tmp_path, max_size_bytes=10)


def test_repo_manifest_and_exported_evidence_are_consistent():
    manifest = json.loads((PROJECT_ROOT / "SUBMISSION_MANIFEST.json").read_text(encoding="utf-8"))
    source_eval = json.loads(
        (PROJECT_ROOT / "artifacts" / "evaluation" / "vmake_test_evaluation.json").read_text(encoding="utf-8")
    )
    exported_metrics = json.loads(
        (PROJECT_ROOT / "artifacts" / "evaluation" / "metrics.json").read_text(encoding="utf-8")
    )

    assert manifest["candidate_models"]["Track_A_Random_Forest"]["accuracy"] == pytest.approx(
        round(source_eval["Track_A_Random_Forest"]["accuracy"], 4)
    )
    assert exported_metrics["models"]["Track_A_Logistic_Regression"]["auc_roc"] == pytest.approx(
        round(source_eval["Track_A_Logistic_Regression"]["auc_roc"], 4)
    )
    assert exported_metrics["models"]["Track_B_Vision_Transformer"]["accuracy"] == pytest.approx(
        round(source_eval["Track_B_Vision_Transformer"]["accuracy"], 4)
    )
