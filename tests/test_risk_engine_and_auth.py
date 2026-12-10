"""
Unit Tests for FraudRiskEngine, Authentication/RBAC, and Biometric Metric Validation.
"""

import hashlib
import math
import sys
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.auth import (
    RoleChecker,
    create_access_token,
    get_current_user_optional,
    hash_password,
    require_authenticated_user,
    verify_password,
)
from ml.evaluation.metrics import calculate_biometric_metrics
from services.risk_engine import FraudRiskEngine


# =============================================================================
# FRAUD RISK ENGINE TESTS
# =============================================================================

def test_risk_engine_weight_validation():
    engine = FraudRiskEngine({
        "similarity": 2.0,
        "image_quality": 1.0,
        "transaction_risk": 1.0,
        "behavioral": 0.0,
    })
    assert engine.weights["similarity"] == pytest.approx(0.5)
    assert engine.weights["image_quality"] == pytest.approx(0.25)
    assert engine.weights["transaction_risk"] == pytest.approx(0.25)
    assert engine.weights["behavioral"] == pytest.approx(0.0)

    with pytest.raises(ValueError, match="Missing required risk weights"):
        FraudRiskEngine({"similarity": 1.0})

    with pytest.raises(ValueError, match="cannot be negative"):
        FraudRiskEngine({
            "similarity": 0.5,
            "image_quality": -0.1,
            "transaction_risk": 0.4,
            "behavioral": 0.2,
        })

    with pytest.raises(ValueError, match="greater than zero"):
        FraudRiskEngine({
            "similarity": 0.0,
            "image_quality": 0.0,
            "transaction_risk": 0.0,
            "behavioral": 0.0,
        })


def test_assess_image_quality_handles_empty_gray_and_bgr():
    assert FraudRiskEngine.assess_image_quality(None) == 0.0
    assert FraudRiskEngine.assess_image_quality(np.array([], dtype=np.uint8)) == 0.0

    flat = np.full((120, 240), 200, dtype=np.uint8)
    sharp = np.full((120, 240), 255, dtype=np.uint8)
    sharp[30:40, 40:200] = 0
    sharp[60:70, 50:180] = 10

    flat_q = FraudRiskEngine.assess_image_quality(flat)
    sharp_q = FraudRiskEngine.assess_image_quality(sharp)
    assert 0.0 <= flat_q < sharp_q <= 1.0

    sharp_bgr = np.stack([sharp, sharp, sharp], axis=-1)
    assert FraudRiskEngine.assess_image_quality(sharp_bgr) == pytest.approx(sharp_q, abs=1e-4)


def test_transaction_risk_tiers_and_validation():
    engine = FraudRiskEngine()

    r_low, f_low = engine.calculate_transaction_risk(500.0, "FORM_VERIFICATION")
    r_mid, f_mid = engine.calculate_transaction_risk(15000.0, "CHEQUE")
    r_crit, f_crit = engine.calculate_transaction_risk(50000.0, "AUTHORIZATION")
    r_mega, f_mega = engine.calculate_transaction_risk(250000.0, "wire_transfer")

    assert r_low < r_mid < r_crit < r_mega <= 1.0
    assert f_low == []
    assert any(f["code"] == "HIGH_VALUE_TIER" for f in f_mid)
    assert any(f["code"] == "CRITICAL_VALUE_TIER" for f in f_crit)
    assert any(f["code"] == "MEGA_VALUE_TRANSACTION" for f in f_mega)
    assert any(f["code"] == "IRREVERSIBLE_CHANNEL_WIRE_TRANSFER" for f in f_mega)

    with pytest.raises(ValueError, match="cannot be negative"):
        engine.calculate_transaction_risk(-100.0, "CHEQUE")

    with pytest.raises(ValueError, match="finite"):
        engine.calculate_transaction_risk(float("nan"), "CHEQUE")

    with pytest.raises(ValueError, match="finite"):
        engine.calculate_transaction_risk(float("inf"), "CHEQUE")


def test_risk_engine_evaluate_decisions_and_guards():
    engine = FraudRiskEngine()

    low = engine.evaluate(
        similarity_score=0.92,
        model_threshold=0.7313,
        image_quality_score=0.95,
        amount=500.0,
        transaction_type="FORM_VERIFICATION",
    )
    assert low["risk_level"] == "LOW"
    assert low["recommended_decision"] == "VERIFIED"
    assert any(f["code"] == "AUTHENTIC_STROKE_CORRELATION" for f in low["risk_factors"])

    medium = engine.evaluate(
        similarity_score=0.68,
        model_threshold=0.7313,
        image_quality_score=0.40,
        amount=12000.0,
        transaction_type="CHEQUE",
    )
    assert medium["risk_level"] == "MEDIUM"
    assert medium["recommended_decision"] == "MANUAL_REVIEW"
    codes_med = {f["code"] for f in medium["risk_factors"]}
    assert {"BORDERLINE_SIMILARITY_MATCH", "POOR_SCAN_RESOLUTION", "HIGH_VALUE_TIER"} <= codes_med

    high = engine.evaluate(
        similarity_score=0.15,
        model_threshold=0.7313,
        image_quality_score=0.20,
        amount=150000.0,
        transaction_type="WIRE_TRANSFER",
        customer_history_anomalies=3,
    )
    assert high["risk_level"] == "HIGH"
    assert high["recommended_decision"] == "REJECTED"
    codes_high = {f["code"] for f in high["risk_factors"]}
    assert {"SEVERE_STROKE_DISCREPANCY", "HISTORICAL_FRAUD_FLAGS", "MEGA_VALUE_TRANSACTION"} <= codes_high

    with pytest.raises(ValueError, match="finite"):
        engine.evaluate(math.nan, 0.73, 0.9, 100.0, "CHEQUE")

    with pytest.raises(ValueError, match="customer_history_anomalies"):
        engine.evaluate(0.8, 0.73, 0.9, 100.0, "CHEQUE", customer_history_anomalies=-1)


# =============================================================================
# AUTHENTICATION & RBAC TESTS
# =============================================================================

def test_password_hashing_and_verification_edge_cases():
    pw = "OfficerSecure!2026"
    hashed = hash_password(pw)
    assert hashed != pw
    assert verify_password(pw, hashed) is True
    assert verify_password("WrongPassword", hashed) is False
    assert verify_password("", hashed) is False
    assert verify_password(pw, "") is False
    assert verify_password(None, hashed) is False

    # Legacy SHA-256 demo hash fallback
    sha_hex = hashlib.sha256(pw.encode("utf-8")).hexdigest()
    assert verify_password(pw, sha_hex) is True
    assert verify_password("WrongPassword", sha_hex) is False


def test_jwt_auth_and_role_checker():
    active_user = MagicMock(username="officer_1", role="OFFICER", status="ACTIVE")
    inactive_user = MagicMock(username="locked_1", role="OFFICER", status="INACTIVE")

    db_active = MagicMock()
    db_active.query.return_value.filter_by.return_value.first.return_value = active_user

    db_inactive = MagicMock()
    db_inactive.query.return_value.filter_by.return_value.first.return_value = inactive_user

    valid_token = create_access_token({"sub": "officer_1", "role": "OFFICER"})
    expired_token = create_access_token(
        {"sub": "officer_1", "role": "OFFICER"},
        expires_delta=timedelta(seconds=-5),
    )

    assert get_current_user_optional(token=None, db=db_active) is None
    assert get_current_user_optional(token="not-a-jwt", db=db_active) is None
    assert get_current_user_optional(token=expired_token, db=db_active) is None
    assert get_current_user_optional(token=valid_token, db=db_inactive) is None
    assert get_current_user_optional(token=valid_token, db=db_active) is active_user

    assert require_authenticated_user(token=valid_token, db=db_active) is active_user

    with pytest.raises(HTTPException) as exc_unauth:
        require_authenticated_user(token=expired_token, db=db_active)
    assert exc_unauth.value.status_code == 401

    with pytest.raises(HTTPException) as exc_inactive:
        require_authenticated_user(token=valid_token, db=db_inactive)
    assert exc_inactive.value.status_code == 401

    officer_only = RoleChecker(["OFFICER", "ADMIN"])
    assert officer_only(user=active_user) is active_user

    admin_only = RoleChecker(["ADMIN"])
    with pytest.raises(HTTPException) as exc_forbidden:
        admin_only(user=active_user)
    assert exc_forbidden.value.status_code == 403


# =============================================================================
# BIOMETRIC METRICS VALIDATION TESTS
# =============================================================================

def test_biometric_metrics_edge_case_validation():
    with pytest.raises(ValueError, match="non-empty"):
        calculate_biometric_metrics(np.array([]), np.array([]))

    with pytest.raises(ValueError, match="equal length"):
        calculate_biometric_metrics(np.array([1, 0]), np.array([0.8]))

    with pytest.raises(ValueError, match="finite"):
        calculate_biometric_metrics(np.array([1, 0]), np.array([0.8, np.nan]))

    with pytest.raises(ValueError, match="binary labels"):
        calculate_biometric_metrics(np.array([1, 2]), np.array([0.8, 0.2]))

    with pytest.raises(ValueError, match="both genuine"):
        calculate_biometric_metrics(np.array([1, 1, 1]), np.array([0.9, 0.8, 0.7]))

    res = calculate_biometric_metrics(
        np.array([1, 1, 0, 0]),
        np.array([0.9, 0.7, 0.4, 0.2]),
        optimal_threshold=0.6,
    )
    assert res["evaluated_threshold"] == pytest.approx(0.6)
    assert res["accuracy"] == pytest.approx(1.0)
    assert res["far"] == pytest.approx(0.0)
    assert res["frr"] == pytest.approx(0.0)
