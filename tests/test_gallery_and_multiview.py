"""Unit tests for multi-reference gallery score aggregation and multi-view preprocessing."""

import math
import sys
from pathlib import Path

import numpy as np
import pytest
import torch
import torch.nn.functional as F
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ml.evaluation.gallery_strategies import (
    VALID_GALLERY_STRATEGIES,
    aggregate_gallery_scores,
)
from ml.preprocessing.multi_view import MultiViewSignaturePreprocessor


def _unit_vec(values) -> torch.Tensor:
    t = torch.tensor(values, dtype=torch.float32)
    return F.normalize(t, p=2, dim=-1)


def _synthetic_signature_array(height: int = 120, width: int = 240) -> np.ndarray:
    img = np.full((height, width), 255, dtype=np.uint8)
    img[40:55, 30:200] = 20
    img[30:90, 90:105] = 15
    return img


@pytest.mark.parametrize("strategy", sorted(VALID_GALLERY_STRATEGIES))
def test_aggregate_gallery_scores_all_strategies_finite_and_bounded(strategy: str):
    gallery = _unit_vec([
        [1.0, 0.0, 0.0, 0.0],
        [0.95, 0.05, 0.0, 0.0],
        [0.90, 0.10, 0.0, 0.0],
    ])
    query = _unit_vec([[0.96, 0.04, 0.0, 0.0]])

    score = aggregate_gallery_scores(query, gallery, strategy=strategy, top_k=2)
    assert math.isfinite(score)
    assert 0.0 <= score <= 1.0


@pytest.mark.parametrize("gallery_size", [1, 2, 3])
@pytest.mark.parametrize("strategy", ["reference_conditioned", "variance_normalized"])
def test_conditioned_and_variance_strategies_avoid_nan_on_small_galleries(
    gallery_size: int, strategy: str
):
    base = _unit_vec([
        [1.0, 0.0, 0.0],
        [0.9, 0.1, 0.0],
        [0.85, 0.15, 0.0],
    ])
    gallery = base[:gallery_size]
    query_1d = _unit_vec([0.95, 0.05, 0.0])

    score = aggregate_gallery_scores(query_1d, gallery, strategy=strategy)
    assert math.isfinite(score)
    assert 0.0 <= score <= 1.0


def test_identical_gallery_embeddings_do_not_divide_by_zero():
    identical_gallery = _unit_vec([[1.0, 0.0, 0.0]] * 3)
    query = _unit_vec([[1.0, 0.0, 0.0]])

    for strategy in ("reference_conditioned", "variance_normalized"):
        score = aggregate_gallery_scores(query, identical_gallery, strategy=strategy)
        assert math.isfinite(score)
        assert 0.0 <= score <= 1.0


def test_aggregate_gallery_scores_input_validation():
    gallery = _unit_vec([[1.0, 0.0, 0.0], [0.9, 0.1, 0.0]])
    query = _unit_vec([[1.0, 0.0, 0.0]])

    with pytest.raises(ValueError, match="Unsupported gallery aggregation strategy"):
        aggregate_gallery_scores(query, gallery, strategy="unknown")

    with pytest.raises(ValueError, match="non-empty 2D tensor"):
        aggregate_gallery_scores(query, torch.empty((0, 3)))

    with pytest.raises(ValueError, match="dimension mismatch"):
        aggregate_gallery_scores(_unit_vec([[1.0, 0.0]]), gallery)

    with pytest.raises(ValueError, match="top_k must be >= 1"):
        aggregate_gallery_scores(query, gallery, strategy="top_k", top_k=0)

    bad_query = torch.tensor([[float("nan"), 0.0, 1.0]])
    with pytest.raises(ValueError, match="finite"):
        aggregate_gallery_scores(bad_query, gallery)


@pytest.mark.parametrize(
    ("mode", "expected_channels"),
    [("single_view", 1), ("two_view", 2), ("three_view", 3)],
)
def test_multiview_preprocessor_modes_and_shapes(mode: str, expected_channels: int):
    prep = MultiViewSignaturePreprocessor(mode=mode, target_size=(64, 96))
    arr = _synthetic_signature_array()
    tensor = prep(arr)

    assert isinstance(tensor, torch.Tensor)
    assert tensor.shape == (expected_channels, 64, 96)
    assert tensor.dtype == torch.float32
    assert torch.isfinite(tensor).all()
    assert float(tensor.min()) >= 0.0
    assert float(tensor.max()) <= 1.0


def test_multiview_preprocessor_accepts_path_str_pil_bgra_and_float(tmp_path: Path):
    prep = MultiViewSignaturePreprocessor(mode="three_view", target_size=(64, 64))
    gray = _synthetic_signature_array()
    img_path = tmp_path / "sig.png"
    Image.fromarray(gray).save(img_path)

    from_path = prep(img_path)
    from_str = prep(str(img_path))
    from_pil = prep(Image.fromarray(gray))
    from_float = prep(gray.astype(np.float32) / 255.0)
    bgra = np.dstack([gray, gray, gray, np.full_like(gray, 255)])
    from_bgra = prep(bgra)

    assert torch.allclose(from_path, from_str)
    assert torch.allclose(from_path, from_pil)
    assert torch.allclose(from_path, from_float)
    assert torch.allclose(from_path, from_bgra)

    np_out = prep.preprocess(img_path, as_tensor=False)
    assert isinstance(np_out, np.ndarray)
    assert np_out.shape == (3, 64, 64)


def test_multiview_preprocessor_validation_and_blank_image(tmp_path: Path):
    with pytest.raises(ValueError, match="Unsupported mode"):
        MultiViewSignaturePreprocessor(mode="four_view")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="target_size must be positive"):
        MultiViewSignaturePreprocessor(target_size=(0, 64))

    prep = MultiViewSignaturePreprocessor(mode="three_view", target_size=(48, 48))

    with pytest.raises(FileNotFoundError):
        prep(tmp_path / "does_not_exist.png")

    with pytest.raises(ValueError, match="must not be empty"):
        prep(np.empty((0, 0), dtype=np.uint8))

    blank = np.full((60, 120), 255, dtype=np.uint8)
    out = prep(blank)
    assert out.shape == (3, 48, 48)
    assert torch.all(out == 0.0)
