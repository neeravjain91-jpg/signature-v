"""
Multi-Reference Signature Gallery Strategies.

Implements banking-grade specimen gallery aggregations:
1. max: Maximum similarity across enrolled reference specimens.
2. mean: Mean similarity across enrolled specimens.
3. top_k: Average of top-k closest specimens (k=2 for a 3-5 specimen gallery).
4. centroid: Distance to the normalized centroid of the enrolled embedding gallery.
5. robust_centroid: Distance to the geometric median / trimmed centroid of enrolled specimens.
6. variance_normalized: Similarity z-score relative to the customer's intra-specimen variance.
7. reference_conditioned: Score normalized against the enrolled specimen similarity baseline.
"""

import math
from typing import Tuple
import numpy as np
import torch
import torch.nn.functional as F

VALID_GALLERY_STRATEGIES = frozenset({
    "max",
    "mean",
    "top_k",
    "centroid",
    "robust_centroid",
    "reference_conditioned",
    "variance_normalized",
})


def _compute_intra_gallery_stats(
    gallery_embs: torch.Tensor,
    default_mean: float = 0.85,
    default_std: float = 0.05,
) -> Tuple[float, float]:
    """Compute intra-gallery pairwise similarity mean and population std without NaN on small galleries."""
    if gallery_embs.size(0) <= 1:
        return default_mean, default_std

    intra_pw = torch.cdist(gallery_embs, gallery_embs, p=2)
    mask = torch.triu(torch.ones_like(intra_pw, dtype=torch.bool), diagonal=1)
    intra_sims = 1.0 / (1.0 + intra_pw[mask])
    intra_mean = float(intra_sims.mean().item())
    # For K == 2 there is only 1 pairwise distance, so fall back to default_std instead of NaN.
    intra_std = float(intra_sims.std(unbiased=False).item()) if intra_sims.numel() > 1 else default_std
    return intra_mean, intra_std


def aggregate_gallery_scores(
    query_emb: torch.Tensor,
    gallery_embs: torch.Tensor,
    strategy: str = "max",
    top_k: int = 2
) -> float:
    """
    Args:
        query_emb: Tensor of shape (1, D) or (D,) - L2 normalized.
        gallery_embs: Tensor of shape (K, D) - L2 normalized enrolled specimens (K >= 1).
        strategy: Aggregation strategy.
        top_k: Number of top similarities averaged when strategy == "top_k".
    Returns:
        Scalar similarity score in [0, 1].
    """
    if strategy not in VALID_GALLERY_STRATEGIES:
        raise ValueError(f"Unsupported gallery aggregation strategy: {strategy!r}")

    if query_emb.ndim == 1:
        query_emb = query_emb.unsqueeze(0)
    if query_emb.ndim != 2 or query_emb.size(0) != 1:
        raise ValueError(f"query_emb must have shape (1, D) or (D,), got {tuple(query_emb.shape)}")
    if gallery_embs.ndim != 2 or gallery_embs.size(0) == 0:
        raise ValueError(f"gallery_embs must be a non-empty 2D tensor, got {tuple(gallery_embs.shape)}")
    if query_emb.size(1) != gallery_embs.size(1):
        raise ValueError(
            f"Embedding dimension mismatch: query has {query_emb.size(1)}, gallery has {gallery_embs.size(1)}"
        )
    if not (torch.isfinite(query_emb).all() and torch.isfinite(gallery_embs).all()):
        raise ValueError("query_emb and gallery_embs must contain only finite values")

    # Pairwise distances from query to all gallery specimens
    dists = torch.norm(gallery_embs - query_emb, p=2, dim=1)  # (K,)
    sims = 1.0 / (1.0 + dists)  # (K,)

    if strategy == "max":
        return float(sims.max().item())
    if strategy == "mean":
        return float(sims.mean().item())
    if strategy == "top_k":
        if top_k < 1:
            raise ValueError(f"top_k must be >= 1, got {top_k}")
        k_val = min(top_k, sims.size(0))
        topk_sims, _ = torch.topk(sims, k=k_val)
        return float(topk_sims.mean().item())
    if strategy == "centroid":
        mean_emb = gallery_embs.mean(dim=0, keepdim=True)
        norm_centroid = F.normalize(mean_emb, p=2, dim=1)
        dist = torch.norm(norm_centroid - query_emb, p=2, dim=1)
        return float((1.0 / (1.0 + dist)).item())
    if strategy == "robust_centroid":
        # Geometric median approximation: specimen closest to all other specimens
        if gallery_embs.size(0) <= 2:
            norm_centroid = F.normalize(gallery_embs.mean(dim=0, keepdim=True), p=2, dim=1)
        else:
            intra_dists = torch.cdist(gallery_embs, gallery_embs, p=2).sum(dim=1)
            med_idx = intra_dists.argmin()
            norm_centroid = gallery_embs[med_idx:med_idx+1]
        dist = torch.norm(norm_centroid - query_emb, p=2, dim=1)
        return float((1.0 / (1.0 + dist)).item())
    if strategy == "reference_conditioned":
        intra_mean, raw_std = _compute_intra_gallery_stats(gallery_embs)
        intra_std = max(raw_std, 0.02)
        raw_max = float(sims.max().item())
        # Conditioned ratio: how close query is to the customer's typical self-similarity
        conditioned = 0.5 + 0.5 * ((raw_max - (intra_mean - intra_std)) / max(2 * intra_std, 0.05))
        return float(np.clip(conditioned, 0.0, 1.0))

    # strategy == "variance_normalized"
    mu, raw_std = _compute_intra_gallery_stats(gallery_embs)
    sigma = max(raw_std, 0.01)
    raw_mean = float(sims.mean().item())
    z_score = max(min((raw_mean - mu) / sigma, 60.0), -60.0)
    return float(1.0 / (1.0 + math.exp(-z_score)))
