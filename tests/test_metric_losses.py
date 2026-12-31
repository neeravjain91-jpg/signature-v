"""Unit tests for Siamese metric learning losses and triplet-mining guards."""

import pytest
import torch
import torch.nn.functional as F

from ml.models.focal_loss import (
    FocalContrastiveLoss,
    FocalHybridMetricLoss,
    compute_batch_hard_triplet_loss,
)
from ml.models.forgery_aware_loss import ForgeryAwareMetricLoss
from ml.models.losses import ContrastiveLoss, CosineContrastiveLoss, HybridMetricLoss


def _unit(vecs: list[list[float]], requires_grad: bool = False) -> torch.Tensor:
    t = torch.tensor(vecs, dtype=torch.float32)
    t = F.normalize(t, p=2, dim=1)
    if requires_grad:
        t = t.clone().detach().requires_grad_(True)
    return t


def test_focal_contrastive_handles_column_labels_without_broadcasting():
    emb1 = _unit([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]])
    emb2 = _unit([[0.9, 0.1], [0.8, 0.6], [0.0, 1.0]])
    labels_1d = torch.tensor([1.0, 0.0, 0.0])
    labels_2d = labels_1d.unsqueeze(1)

    loss_fn = FocalContrastiveLoss(margin=1.0, gamma=1.5)
    loss_1d = loss_fn(emb1, emb2, labels_1d)
    loss_2d = loss_fn(emb1, emb2, labels_2d)

    assert loss_1d.ndim == 0
    assert torch.allclose(loss_1d, loss_2d, atol=1e-6)


def test_focal_and_forgery_loss_parameter_and_shape_validation():
    emb1 = _unit([[1.0, 0.0], [0.0, 1.0]])
    emb2 = _unit([[1.0, 0.0], [1.0, 0.0]])

    with pytest.raises(ValueError, match="margin must be > 0"):
        FocalContrastiveLoss(margin=0.0)
    with pytest.raises(ValueError, match="gamma must be >= 0"):
        FocalContrastiveLoss(gamma=-0.5)
    with pytest.raises(ValueError, match="alpha and beta must be >= 0"):
        FocalHybridMetricLoss(alpha=1.0, beta=-0.1)
    with pytest.raises(ValueError, match="Margins must be > 0"):
        ForgeryAwareMetricLoss(margin_skilled=0.0)

    loss_fn = ForgeryAwareMetricLoss()
    with pytest.raises(ValueError, match="matching 2D embedding tensors"):
        loss_fn(emb1, emb2[:, :1], torch.tensor([1.0, 0.0]))
    with pytest.raises(ValueError, match="labels matching batch size"):
        loss_fn(emb1, emb2, torch.tensor([1.0]))
    with pytest.raises(ValueError, match="pair_types length"):
        loss_fn(emb1, emb2, torch.tensor([1.0, 0.0]), pair_types=["genuine_genuine"])


def test_forged_pairs_are_never_pulled_together_by_triplet_mining():
    # Pair 0 is genuine and already well-separated from negative Pair 1's emb2.
    # Pair 1 is a forged pair that is close (distance ~0.28): triplet mining must NOT
    # treat Pair 1 as a positive pair or decrease loss when beta increases.
    emb1 = _unit([[1.0, 0.0], [0.0, 1.0]], requires_grad=True)
    emb2 = _unit([[1.0, 0.0], [0.28, 0.96]], requires_grad=True)
    labels = torch.tensor([1.0, 0.0])

    # Verify helper isolates genuine anchors from forged pairs cleanly
    triplet_only = compute_batch_hard_triplet_loss(emb1, emb2, labels, triplet_margin=0.3)
    assert float(triplet_only.item()) == pytest.approx(0.0, abs=1e-6)

    loss_no_triplet = FocalHybridMetricLoss(alpha=1.0, beta=0.0, triplet_margin=0.3)(emb1, emb2, labels)
    loss_with_triplet = FocalHybridMetricLoss(alpha=1.0, beta=0.5, triplet_margin=0.3)(emb1, emb2, labels)
    assert torch.allclose(loss_no_triplet, loss_with_triplet, atol=1e-6)

    # Check ForgeryAwareMetricLoss gradient pushes forged emb2[1] AWAY from emb1[1]
    fa_loss = ForgeryAwareMetricLoss(alpha=1.0, beta=0.5, triplet_margin=0.35)(
        emb1, emb2, labels, pair_types=["genuine_genuine", "skilled_forgery"]
    )
    fa_loss.backward()
    assert emb2.grad is not None and torch.isfinite(emb2.grad).all()
    # Negative gradient step on emb2[1] should increase distance from emb1[1]
    stepped = F.normalize((emb2 - 0.05 * emb2.grad).detach(), p=2, dim=1)
    old_dist = float(F.pairwise_distance(emb1[1:2], emb2[1:2]).item())
    new_dist = float(F.pairwise_distance(emb1[1:2], stepped[1:2]).item())
    assert new_dist > old_dist


def test_single_class_batches_produce_finite_losses_and_gradients():
    for label_val in (1.0, 0.0):
        emb1 = _unit([[1.0, 0.0], [0.7, 0.7]], requires_grad=True)
        emb2 = _unit([[0.9, 0.4], [0.5, 0.8]], requires_grad=True)
        labels = torch.tensor([label_val, label_val])

        for loss_fn in (
            FocalHybridMetricLoss(),
            ForgeryAwareMetricLoss(),
        ):
            loss = loss_fn(emb1, emb2, labels)
            assert torch.isfinite(loss)
            loss.backward()
            assert emb1.grad is not None and torch.isfinite(emb1.grad).all()
            emb1.grad.zero_()
            emb2.grad.zero_()


def test_forgery_aware_penalizes_skilled_forgery_more_than_random_forgery():
    emb1 = _unit([[1.0, 0.0], [1.0, 0.0]])
    emb2 = _unit([[0.8, 0.6], [0.8, 0.6]])
    labels = torch.tensor([0.0, 0.0])

    loss_fn = ForgeryAwareMetricLoss(
        margin_random=1.0,
        margin_skilled=1.25,
        skilled_multiplier=2.0,
        beta=0.0,
    )
    skilled_loss = loss_fn(emb1, emb2, labels, pair_types=["skilled_forgery", "skilled_forgery"])
    random_loss = loss_fn(emb1, emb2, labels, pair_types=["random_forgery", "random_forgery"])

    assert float(skilled_loss.item()) > float(random_loss.item())


def test_core_losses_smoke_and_gradient_flow():
    emb1 = _unit([[1.0, 0.0], [0.0, 1.0]], requires_grad=True)
    emb2 = _unit([[0.95, 0.3], [0.2, 0.98]], requires_grad=True)
    labels = torch.tensor([1.0, 0.0])

    c_loss = ContrastiveLoss(margin=1.0)(emb1, emb2, labels)
    cos_loss = CosineContrastiveLoss(margin=0.3)(emb1, emb2, labels)
    h_loss, breakdown = HybridMetricLoss(alpha=1.0, beta=0.5)(emb1, emb2, labels)

    assert torch.isfinite(c_loss) and torch.isfinite(cos_loss) and torch.isfinite(h_loss)
    assert set(breakdown.keys()) == {"total_loss", "contrastive_loss", "triplet_loss"}
    h_loss.backward()
    assert emb1.grad is not None and torch.isfinite(emb1.grad).all()
