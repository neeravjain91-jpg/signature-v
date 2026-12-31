"""
Focal Metric Loss Formulations for Offline Signature Verification.

Addresses the hard-example and skilled-forgery false acceptance problem:
Down-weights easily separated genuine pairs and easily rejected random impostors.
Concentrates gradients on hard border pairs (e.g. skilled forgeries mimicking strokes).
Includes sample-difficulty attenuation to prevent outlier / noisy samples from exploding gradients.
"""

import torch
import torch.nn as nn
import torch.nn.functional as F


def validate_pair_inputs(
    emb1: torch.Tensor,
    emb2: torch.Tensor,
    labels: torch.Tensor,
) -> torch.Tensor:
    """Validate paired embedding batches and normalize binary labels to shape (B,)."""
    if emb1.ndim != 2 or emb2.ndim != 2 or emb1.shape != emb2.shape:
        raise ValueError(
            f"Expected matching 2D embedding tensors (B, D), got {tuple(emb1.shape)} and {tuple(emb2.shape)}."
        )
    batch_size = emb1.size(0)
    if batch_size == 0:
        raise ValueError("Embedding batch must be non-empty.")
    if labels.numel() != batch_size:
        raise ValueError(
            f"Expected {batch_size} labels matching batch size, got shape {tuple(labels.shape)}."
        )
    return labels.reshape(-1).to(dtype=emb1.dtype, device=emb1.device)


def compute_batch_hard_triplet_loss(
    emb1: torch.Tensor,
    emb2: torch.Tensor,
    labels: torch.Tensor,
    triplet_margin: float,
) -> torch.Tensor:
    """Mine hardest negative questioned samples for genuine anchor pairs only."""
    pos_mask = labels > 0.5
    neg_mask = ~pos_mask
    if pos_mask.sum() == 0 or neg_mask.sum() == 0:
        return emb1.sum() * 0.0

    pos_emb1 = emb1[pos_mask]
    pos_emb2 = emb2[pos_mask]
    neg_emb2 = emb2[neg_mask]

    d_pos = F.pairwise_distance(pos_emb1, pos_emb2, p=2, eps=1e-9)
    dist_matrix = torch.cdist(pos_emb1, neg_emb2, p=2)
    hardest_neg, _ = dist_matrix.min(dim=1)
    return F.relu(d_pos - hardest_neg + triplet_margin).mean()


class FocalContrastiveLoss(nn.Module):
    """
    Focal Contrastive Loss:
    L(y, d) = y * (d/2)^gamma * (1/2 * d^2) + (1 - y) * (1 - d/m)^gamma * (1/2 * max(0, m - d)^2)
    where gamma >= 0 dynamically modulates loss weight based on sample hardness.
    """
    def __init__(self, margin: float = 1.0, gamma: float = 1.0, max_weight: float = 3.0):
        super().__init__()
        if margin <= 0:
            raise ValueError(f"margin must be > 0, got {margin}")
        if gamma < 0:
            raise ValueError(f"gamma must be >= 0, got {gamma}")
        if max_weight < 0.1:
            raise ValueError(f"max_weight must be >= 0.1, got {max_weight}")
        self.margin = margin
        self.gamma = gamma
        self.max_weight = max_weight

    def forward(self, emb1: torch.Tensor, emb2: torch.Tensor, label: torch.Tensor) -> torch.Tensor:
        labels = validate_pair_inputs(emb1, emb2, label)
        distances = F.pairwise_distance(emb1, emb2, p=2, eps=1e-9)

        # Positive pairs: hard when distance is large
        pos_norm_dist = torch.clamp(distances / 2.0, 0.0, 1.0)
        pos_weight = torch.clamp((pos_norm_dist) ** self.gamma, 0.1, self.max_weight)
        pos_loss = 0.5 * torch.pow(distances, 2) * pos_weight

        # Negative pairs: hard when distance is small (close to 0, under margin)
        # Violating distance ratio = max(0, margin - distance) / margin
        violating = torch.clamp(self.margin - distances, min=0.0)
        neg_norm_hardness = torch.clamp(violating / self.margin, 0.0, 1.0)
        neg_weight = torch.clamp((neg_norm_hardness) ** self.gamma, 0.1, self.max_weight)
        neg_loss = 0.5 * torch.pow(violating, 2) * neg_weight

        loss = labels * pos_loss + (1.0 - labels) * neg_loss
        return loss.mean()


class FocalHybridMetricLoss(nn.Module):
    """
    Combines Focal Contrastive Loss with Online In-Batch Hardest Triplet Mining.
    L_total = alpha * L_focal_contrastive + beta * L_triplet_hardest
    """
    def __init__(
        self,
        alpha: float = 1.0,
        beta: float = 0.5,
        contrastive_margin: float = 1.0,
        triplet_margin: float = 0.3,
        gamma: float = 1.0
    ):
        super().__init__()
        if alpha < 0 or beta < 0:
            raise ValueError(f"alpha and beta must be >= 0, got alpha={alpha}, beta={beta}")
        if triplet_margin < 0:
            raise ValueError(f"triplet_margin must be >= 0, got {triplet_margin}")
        self.alpha = alpha
        self.beta = beta
        self.focal_contrastive = FocalContrastiveLoss(margin=contrastive_margin, gamma=gamma)
        self.triplet_margin = triplet_margin

    def forward(
        self,
        emb1: torch.Tensor,
        emb2: torch.Tensor,
        labels: torch.Tensor
    ) -> torch.Tensor:
        flat_labels = validate_pair_inputs(emb1, emb2, labels)
        loss_fc = self.focal_contrastive(emb1, emb2, flat_labels)
        triplet_loss = compute_batch_hard_triplet_loss(
            emb1, emb2, flat_labels, self.triplet_margin
        )

        total_loss = self.alpha * loss_fc + self.beta * triplet_loss
        return total_loss
