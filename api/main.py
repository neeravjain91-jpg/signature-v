"""
SIGNATURE VMAKE — Intelligent Signature Verification & Fraud Risk Assessment Platform.
Production FastAPI Application.

Implements all Core Platform Modules:
- Module A: Authentication & RBAC (JWT, Bcrypt)
- Module B: Customer Profile Management
- Module C: Biometric Signature Enrollment
- Module D: Multi-Track Signature Verification (Siamese ResNet, HF Vision Transformer, Classical Sklearn)
- Module E: Transaction Ledger Management
- Module F: Multi-Factor Fraud Risk Engine
- Module G: Compliance Officer Manual Review Queue
- Module H: Immutable Audit Trail & Regulatory Non-Repudiation
- Module I: Model Registry & Three-Track Benchmark Comparison
- Module J: Real-time Executive KPI Dashboard
"""

import sys
import os
import json
import logging
import time
import uuid
import tempfile
from collections import deque, defaultdict
from pathlib import Path
from typing import Optional, List, Dict, Any
from decimal import Decimal

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import FastAPI, Depends, HTTPException, Request, UploadFile, File, Form, status, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from database.models import (
    Base, User, Customer, Account, Transaction, Signature,
    VerificationAttempt, RiskAssessment, ManualReview, AuditLog, ModelVersion
)
from services.verification_service import BankingVerificationService
from api.auth import (
    hash_password, verify_password, create_access_token,
    require_authenticated_user, RoleChecker, get_current_user_optional
)

from database.session import get_db, engine

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EVAL_BENCHMARK_PATH = PROJECT_ROOT / "artifacts" / "evaluation" / "vmake_test_evaluation.json"

app = FastAPI(
    title="SIGNATURE VMAKE — Intelligent Signature Verification Platform",
    description="Enterprise AI-powered signature verification and multi-factor fraud risk assessment platform for banking workflows.",
    version="1.0.0"
)

logger = logging.getLogger("synapse.api")
_LATENCY_SAMPLES: deque = deque(maxlen=500)
_LOGIN_ATTEMPTS: Dict[str, deque] = defaultdict(deque)
_LOGIN_RATE_LIMIT_MAX = 20
_LOGIN_RATE_LIMIT_WINDOW_S = 60.0


def _compute_p95(samples: deque) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = max(0, int(len(ordered) * 0.95) - 1)
    return round(ordered[idx], 2)


app.add_middleware(GZipMiddleware, minimum_size=500)

_raw_origins = os.getenv("ALLOWED_ORIGINS", "*")
_allowed_origins = [o.strip() for o in _raw_origins.split(",") if o.strip()] or ["*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=("*" not in _allowed_origins),
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def observability_and_security_headers(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    _LATENCY_SAMPLES.append(duration_ms)

    response.headers["X-Process-Time-Ms"] = str(duration_ms)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

    if request.url.path != "/api/v1/health":
        logger.info(
            json.dumps({
                "service": "synapse-api",
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
            })
        )
    return response


@app.get("/api/v1/metrics", tags=["System Diagnostics"])
def api_metrics():
    """Returns rolling API latency statistics including p95 latency."""
    return {
        "service": "synapse-api",
        "sample_count": len(_LATENCY_SAMPLES),
        "p95_latency_ms": _compute_p95(_LATENCY_SAMPLES),
        "avg_latency_ms": round(sum(_LATENCY_SAMPLES) / len(_LATENCY_SAMPLES), 2) if _LATENCY_SAMPLES else 0.0,
    }


# Pydantic Schemas
class LoginRequest(BaseModel):
    username: str = Field(..., examples=["officer_marcus"])
    password: str = Field(..., examples=["OfficerSecure!2026"])


class CustomerCreateRequest(BaseModel):
    customer_reference: str = Field(..., examples=["DEMO-CUST-003"])
    full_name: str = Field(..., examples=["Claire Davies"])
    phone_reference: Optional[str] = Field("sha256:phone_hash_99", examples=["sha256:phone_hash_99"])


class TransactionCreateRequest(BaseModel):
    account_reference: str = Field(..., examples=["DEMO-ACC-CHK-8802"])
    transaction_reference: str = Field(..., examples=["DEMO-TXN-CHEQUE-201"])
    transaction_type: str = Field("CHEQUE", examples=["CHEQUE"])
    amount: float = Field(5000.0, examples=[5000.0])
    currency: str = Field("USD", examples=["USD"])


class AdjudicateReviewRequest(BaseModel):
    reviewer_username: str = Field(..., examples=["officer_marcus"])
    decision: str = Field(..., examples=["APPROVED"])
    review_comment: str = Field(..., examples=["Phone verification confirmed with account holder; natural variation approved."])


class VerifyDemoRequest(BaseModel):
    amount: float = Field(4500.0, examples=[4500.0])
    transaction_type: str = Field("CHEQUE", examples=["CHEQUE"])
    sample_type: Optional[str] = Field(None, examples=["genuine", "forged"])
    transaction_reference: Optional[str] = Field("DEMO-TXN-CHEQUE-101", examples=["DEMO-TXN-CHEQUE-101"])
    model_track: Optional[str] = Field(None, examples=["transformer", "random_forest", "svm", "logistic"])


# =============================================================================
# FRONTEND MULTI-PAGE APPLICATION ROUTES & STATIC ASSET MOUNT
# =============================================================================
assets_path = PROJECT_ROOT / "web" / "assets"
if assets_path.exists():
    app.mount("/assets", StaticFiles(directory=str(assets_path)), name="assets")


def _serve_page(filename: str) -> HTMLResponse:
    html_path = PROJECT_ROOT / "web" / filename
    if html_path.exists():
        with open(html_path, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(content=f"<h1>Page {filename} not found</h1>", status_code=404)


@app.get("/", response_class=HTMLResponse, tags=["Web Interface"])
def serve_overview():
    """Serves the Overview & System Dashboard page."""
    return _serve_page("index.html")


@app.get("/overview", response_class=HTMLResponse, tags=["Web Interface"])
def serve_overview_alias():
    """Alias for Overview page."""
    return _serve_page("index.html")


@app.get("/manual-workflow", response_class=HTMLResponse, tags=["Web Interface"])
def serve_manual_workflow():
    """Serves the Manual Signature Registration & AI Verification page."""
    return _serve_page("manual-workflow.html")


@app.get("/verification-studio", response_class=HTMLResponse, tags=["Web Interface"])
def serve_verification_studio():
    """Serves the Cheque & Voucher Verification Studio page."""
    return _serve_page("verification-studio.html")


@app.get("/model-comparison", response_class=HTMLResponse, tags=["Web Interface"])
def serve_model_comparison():
    """Serves the Machine Learning Candidate Model Comparison page."""
    return _serve_page("model-comparison.html")


@app.get("/compliance-queue", response_class=HTMLResponse, tags=["Web Interface"])
def serve_compliance_queue():
    """Serves the Compliance Officer Adjudication Queue page."""
    return _serve_page("compliance-queue.html")


@app.get("/audit-timeline", response_class=HTMLResponse, tags=["Web Interface"])
def serve_audit_timeline():
    """Serves the Forensic Audit Trail & Regulatory Timeline page."""
    return _serve_page("audit-timeline.html")


@app.get("/model-registry", response_class=HTMLResponse, tags=["Web Interface"])
def serve_model_registry():
    """Serves the Model Registry & Live Health Diagnostics page."""
    return _serve_page("model-registry.html")


@app.get("/api/v1/health", tags=["System Diagnostics"])
def health_check(db: Session = Depends(get_db)):
    """Verifies API status, active model version, and database connectivity."""
    model = db.query(ModelVersion).filter_by(status="PRODUCTION").first() or db.query(ModelVersion).first()
    model_name = model.model_name if model else "HF_Vision_Transformer"
    model_version = model.version if model else "v1.0.0"
    threshold_val = float(model.threshold) if model else 0.7313
    arch = model.architecture if model else "Vision Transformer (facebook/deit-tiny-patch16-224)"

    return {
        "status": "HEALTHY",
        "service": "SIGNATURE VMAKE — AI-Powered Signature Verification & Banking Document Authentication System",
        "database": "CONNECTED",
        "active_model": {
            "name": model_name,
            "version": model_version,
            "threshold": threshold_val,
            "single_pair_threshold": threshold_val,
            "architecture": arch,
            "track": "Track B (Vision Transformer Production Default)"
        },
        "available_tracks": ["transformer", "random_forest", "svm", "logistic", "sklearn"]
    }


@app.get("/api/v1/models/health", tags=["System Diagnostics"])
def models_health():
    """
    Returns actual runtime loading readiness for all synopsis candidate models:
    - Track B: Hugging Face Vision Transformer (Production Default)
    - Track A1: Classical SVM Baseline
    - Track A2: Classical Random Forest
    - Track A3: Classical Logistic Regression
    """
    import time
    from ml.inference.verify_signature import get_model_verifier

    sample_ref = str(PROJECT_ROOT / "data" / "raw" / "signatures" / "full_org" / "original_46_1.png")
    sample_sub = str(PROJECT_ROOT / "data" / "raw" / "signatures" / "full_org" / "original_46_2.png")
    samples_exist = Path(sample_ref).exists() and Path(sample_sub).exists()

    candidate_checks = [
        ("transformer", "transformer", "artifacts/models/transformer_signature_model.pt"),
        ("svm", "svm", "artifacts/models/classical_svm_model.joblib"),
        ("random_forest", "random_forest", "artifacts/models/classical_random_forest_model.joblib"),
        ("logistic", "logistic", "artifacts/models/classical_logistic_model.joblib"),
    ]

    models_status = {}
    for key, track_id, ckpt_str in candidate_checks:
        ckpt_path = PROJECT_ROOT / ckpt_str
        if not ckpt_path.exists():
            models_status[key] = {"status": "unavailable", "reason": f"checkpoint missing at {ckpt_str}"}
            continue
        try:
            t0 = time.time()
            v = get_model_verifier(track_id)
            if not samples_exist:
                raise FileNotFoundError("Diagnostic sample signature files not found.")
            res = v.verify(sample_ref, sample_sub)
            lat = (time.time() - t0) * 1000.0
            models_status[key] = {
                "status": "ready",
                "model_name": v.model_name,
                "model_version": v.model_version,
                "model_type": v.model_type,
                "threshold": float(v.threshold),
                "checkpoint": str(ckpt_path).replace("\\", "/"),
                "test_inference": {
                    "status": "verified",
                    "similarity_score": round(float(res.similarity_score), 4),
                    "decision": str(res.decision),
                    "latency_ms": round(lat, 2)
                }
            }
        except Exception as e:
            models_status[key] = {"status": "unavailable", "reason": str(e)}

    # Alias sklearn -> svm for backward compatibility
    if "svm" in models_status:
        models_status["sklearn"] = models_status["svm"]

    all_ready = all(info.get("status") == "ready" for info in models_status.values())
    return {
        "status": "ready" if all_ready else "partial",
        "models": models_status
    }



@app.get("/api/v1/sample-image", tags=["Web Interface"])
def serve_sample_image(type: str = Query("genuine_ref")):
    """Returns sample signature images for web studio visualizer."""
    if type == "genuine_ref":
        p = PROJECT_ROOT / "data" / "raw" / "signatures" / "full_org" / "original_46_1.png"
    elif type == "genuine_sub":
        p = PROJECT_ROOT / "data" / "raw" / "signatures" / "full_org" / "original_46_2.png"
    else:
        p = PROJECT_ROOT / "data" / "raw" / "signatures" / "full_forg" / "forgeries_46_1.png"

    if p.exists():
        return FileResponse(p, media_type="image/png")
    raise HTTPException(status_code=404, detail="Sample image not found on disk.")


# =============================================================================
# MODULE A: AUTHENTICATION & RBAC
# =============================================================================
@app.post("/api/v1/auth/login", tags=["Module A: Authentication"])
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """Authenticates user and returns RFC 7519 signed JWT token."""
    client_ip = (request.client.host if request.client else "unknown")
    now = time.time()
    attempts = _LOGIN_ATTEMPTS[client_ip]
    while attempts and now - attempts[0] > _LOGIN_RATE_LIMIT_WINDOW_S:
        attempts.popleft()
    if len(attempts) >= _LOGIN_RATE_LIMIT_MAX:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please try again later."
        )
    attempts.append(now)

    user = db.query(User).filter_by(username=payload.username).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password."
        )

    token = create_access_token(data={"sub": user.username, "role": user.role, "uid": str(user.user_id)})
    return {
        "access_token": token,
        "token_type": "bearer",
        "username": user.username,
        "role": user.role
    }


@app.get("/api/v1/auth/me", tags=["Module A: Authentication"])
def get_me(current_user: User = Depends(require_authenticated_user)):
    """Returns profile for currently authenticated user."""
    return {
        "user_id": str(current_user.user_id),
        "username": current_user.username,
        "email": current_user.email,
        "role": current_user.role,
        "status": current_user.status
    }


# =============================================================================
# MODULE B: CUSTOMER MANAGEMENT
# =============================================================================
@app.get("/api/v1/customers", tags=["Module B: Customer Management"])
def list_customers(db: Session = Depends(get_db)):
    """Lists bank customers, accounts, and registered signature specimens."""
    customers = db.query(Customer).all()
    results = []
    for c in customers:
        results.append({
            "customer_id": str(c.customer_id),
            "customer_reference": c.customer_reference,
            "full_name": c.full_name,
            "status": c.status,
            "accounts_count": len(c.accounts),
            "enrolled_signatures_count": sum(1 for s in c.signatures if s.signature_type == "ENROLLED")
        })
    return {"customers": results}


@app.post("/api/v1/customers", tags=["Module B: Customer Management"])
def create_customer(payload: CustomerCreateRequest, db: Session = Depends(get_db)):
    """Registers a new bank customer profile."""
    existing = db.query(Customer).filter_by(customer_reference=payload.customer_reference).first()
    if existing:
        raise HTTPException(status_code=400, detail="Customer reference already exists.")

    new_cust = Customer(
        customer_id=uuid.uuid4(),
        customer_reference=payload.customer_reference,
        full_name=payload.full_name,
        phone_reference=payload.phone_reference,
        status="ACTIVE"
    )
    db.add(new_cust)
    db.commit()
    return {"message": "Customer registered successfully", "customer_reference": new_cust.customer_reference}


@app.get("/api/v1/customers/{customer_id}", tags=["Module B: Customer Management"])
def get_customer(customer_id: str, db: Session = Depends(get_db)):
    """Retrieves customer profile and account details by customer_id or customer_reference."""
    cust = db.query(Customer).filter_by(customer_reference=customer_id).first()
    if not cust:
        try:
            u_id = uuid.UUID(customer_id)
            cust = db.query(Customer).filter_by(customer_id=u_id).first()
        except ValueError:
            pass
    if not cust:
        raise HTTPException(status_code=404, detail=f"Customer '{customer_id}' not found.")

    enrolled_sigs = [s for s in cust.signatures if s.signature_type == "ENROLLED" and s.status == "ACTIVE"]
    return {
        "customer_id": str(cust.customer_id),
        "customer_reference": cust.customer_reference,
        "full_name": cust.full_name,
        "phone_reference": cust.phone_reference,
        "status": cust.status,
        "accounts": [
            {
                "account_id": str(a.account_id),
                "account_reference": a.account_reference,
                "account_type": a.account_type,
                "balance": float(a.balance) if hasattr(a, "balance") and a.balance is not None else 0.0,
                "status": a.status
            } for a in cust.accounts
        ],
        "active_signatures_count": len(enrolled_sigs),
        "created_at": cust.created_at.isoformat() if hasattr(cust, "created_at") and cust.created_at else None
    }


# =============================================================================
# FILE VALIDATION & SECURITY
# =============================================================================
MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB
ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tiff", ".bmp"}


def validate_uploaded_image(filename: str, content: bytes) -> str:
    """Validates uploaded image size, format integrity, and restricts file extensions."""
    if len(content) > MAX_FILE_SIZE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File size exceeds maximum allowed limit of {MAX_FILE_SIZE_BYTES // (1024 * 1024)} MB."
        )
    suffix = Path(filename).suffix.lower() if filename else ".png"
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file extension '{suffix}'. Allowed formats: {sorted(list(ALLOWED_EXTENSIONS))}"
        )
    return suffix


# =============================================================================
# MODULE C & D: SIGNATURE ENROLLMENT & VERIFICATION
# =============================================================================
@app.post("/api/v1/signatures/enroll", tags=["Module C: Signature Enrollment"])
@app.post("/signatures/enroll", tags=["Module C: Signature Enrollment"])
async def enroll_signature(
    customer_reference: Optional[str] = Form(None, examples=["DEMO-CUST-001"]),
    customer_id: Optional[str] = Form(None, examples=["DEMO-CUST-001"]),
    signature_file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """
    Enrolls a genuine reference specimen for a customer.
    Persists physical specimen into the vault on disk, validates image decoding,
    computes biometric quality score, and stores embedding under the active model version.
    """
    target_cust = (customer_reference or customer_id or "").strip()
    if not target_cust:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either customer_reference or customer_id must be provided for enrollment."
        )

    service = BankingVerificationService(db_session=db)
    content = await signature_file.read()
    suffix = validate_uploaded_image(signature_file.filename, content)

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    try:
        return service.enroll_customer_signature(customer_reference=target_cust, image_path=tmp_path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


@app.get("/api/v1/customers/{customer_id}/signatures", tags=["Module C: Signature Enrollment"])
@app.get("/api/v1/signatures/customer/{customer_id}", tags=["Module C: Signature Enrollment"])
@app.get("/signatures/customer/{customer_id}", tags=["Module C: Signature Enrollment"])
def get_customer_signatures_endpoint(customer_id: str, db: Session = Depends(get_db)):
    """Retrieves all registered active and historical signature specimens for a customer."""
    service = BankingVerificationService(db_session=db)
    return service.get_customer_signatures(customer_id)


@app.get("/api/v1/signatures/{signature_id}/image", tags=["Module C: Signature Enrollment"])
@app.get("/signatures/{signature_id}/image", tags=["Module C: Signature Enrollment"])
def get_signature_image_endpoint(signature_id: str, db: Session = Depends(get_db)):
    """Serves the physical signature specimen image from the secure vault."""
    try:
        u_id = uuid.UUID(signature_id)
        sig = db.query(Signature).filter_by(signature_id=u_id).first()
    except ValueError:
        sig = db.query(Signature).filter(Signature.signature_id == signature_id).first()

    if not sig:
        raise HTTPException(status_code=404, detail="Signature specimen not found.")

    ref_path = Path(sig.storage_reference)
    if not ref_path.is_absolute() and not ref_path.exists():
        ref_path = PROJECT_ROOT / ref_path
    if ref_path.exists() and ref_path.is_file():
        return FileResponse(ref_path, media_type="image/png")

    # Fallback to local sample image if vault reference is symbolic/legacy
    fallback_sample = PROJECT_ROOT / "data" / "raw" / "signatures" / "full_org" / "original_46_1.png"
    if fallback_sample.exists():
        return FileResponse(fallback_sample, media_type="image/png")

    raise HTTPException(status_code=404, detail="Physical signature file not found on disk.")


@app.post("/api/v1/signatures/{signature_id}/deactivate", tags=["Module C: Signature Enrollment"])
@app.post("/signatures/{signature_id}/deactivate", tags=["Module C: Signature Enrollment"])
def deactivate_signature_endpoint(signature_id: str, db: Session = Depends(get_db)):
    """Deactivates a registered signature reference, updating status to SUPERSEDED."""
    service = BankingVerificationService(db_session=db)
    try:
        return service.deactivate_signature(signature_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/v1/verifications/verify", tags=["Module D: Signature Verification"])
@app.post("/verifications/verify", tags=["Module D: Signature Verification"])
async def verify_signature(
    submitted_signature: UploadFile = File(...),
    customer_reference: Optional[str] = Form(None, examples=["DEMO-CUST-001"]),
    customer_id: Optional[str] = Form(None, examples=["DEMO-CUST-001"]),
    mode: Optional[str] = Form("single", examples=["single", "gallery"]),
    threshold: Optional[float] = Form(None),
    transaction_reference: Optional[str] = Form(None, examples=["DEMO-TXN-CHEQUE-101"]),
    model_track: Optional[str] = Form(None, examples=["transformer", "random_forest", "svm", "logistic"]),
    request_reference: Optional[str] = Form(None),
    db: Session = Depends(get_db)
):
    """
    Executes AI biometric signature verification.
    Supports:
    1. Direct Customer Verification (Mode 1: Single Reference, Mode 2: Multi-specimen Gallery)
    2. Cheque Transaction Verification with Multi-Factor Fraud Risk Engine
    """
    content = await submitted_signature.read()
    suffix = validate_uploaded_image(submitted_signature.filename, content)

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    try:
        service = BankingVerificationService(db_session=db)
        target_cust = (customer_reference or customer_id or "").strip()
        if target_cust:
            # Direct Customer Verification Workflow (Single Reference or Multi-Specimen Gallery)
            return service.verify_customer_signature(
                customer_reference=target_cust,
                submitted_signature_path=tmp_path,
                mode=mode or "single",
                threshold=threshold,
                request_reference=request_reference,
                model_track=model_track
            )
        elif transaction_reference:
            # Cheque / Ledger Transaction Verification Workflow
            return service.verify_transaction(
                transaction_reference=transaction_reference,
                submitted_signature_path=tmp_path,
                request_reference=request_reference,
                model_track=model_track
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Either customer_reference (or customer_id) or transaction_reference must be provided."
            )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Model artifact unavailable: {str(e)}"
        )
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


@app.post("/api/v1/verifications/verify-demo", tags=["Module D: Signature Verification"])
def verify_demo(payload: VerifyDemoRequest, db: Session = Depends(get_db)):
    """Interactive demo verification for testing live from the web dashboard."""
    # Use real test signature from disk (CEDAR writer 46)
    if payload.sample_type:
        rel_sub = "data/raw/signatures/full_org/original_46_2.png" if payload.sample_type == "genuine" else "data/raw/signatures/full_forg/forgeries_46_1.png"
    else:
        rel_sub = "data/raw/signatures/full_org/original_46_2.png" if payload.amount < 10000 else "data/raw/signatures/full_forg/forgeries_46_1.png"
    sample_sub = str(PROJECT_ROOT / rel_sub)

    txn_ref = payload.transaction_reference or "DEMO-TXN-CHEQUE-101"
    try:
        service = BankingVerificationService(db_session=db)
        return service.verify_transaction(
            transaction_reference=txn_ref,
            submitted_signature_path=sample_sub,
            amount_override=payload.amount,
            transaction_type_override=payload.transaction_type,
            model_track=payload.model_track
        )
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Model artifact unavailable: {str(e)}"
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/v1/verifications/pending-reviews", tags=["Module G: Manual Review Queue"])
def list_pending_reviews(db: Session = Depends(get_db)):
    """Retrieves all verifications flagged for compliance review."""
    pending = db.query(VerificationAttempt).filter_by(decision="MANUAL_REVIEW").all()
    results = []
    for v in pending:
        if not v.manual_reviews:
            risk = v.risk_assessment
            txn = v.transaction
            cust = v.customer or (txn.account.customer if (txn and txn.account) else None)
            cust_name = cust.full_name if cust else "Authorized Signer"
            results.append({
                "verification_id": str(v.verification_id),
                "transaction_reference": txn.transaction_reference if txn else "FORM-CLEARANCE",
                "amount": float(txn.amount) if txn else 0.0,
                "currency": txn.currency if txn else "USD",
                "transaction_type": txn.transaction_type if txn else "FORM_VERIFICATION",
                "customer_name": cust_name,
                "similarity_score": float(v.similarity_score),
                "threshold_used": float(v.threshold_used),
                "overall_risk_score": float(risk.overall_risk_score) if risk else None,
                "risk_level": risk.risk_level if risk else None,
                "created_at": v.created_at.isoformat()
            })
    return {"pending_reviews_count": len(results), "queue": results}


@app.get("/api/v1/verifications/{verification_id}", tags=["Module D: Signature Verification"])
def get_verification(verification_id: str, db: Session = Depends(get_db)):
    """Retrieves full details for a specific verification attempt."""
    verif = None
    try:
        u_id = uuid.UUID(verification_id)
        verif = db.query(VerificationAttempt).filter_by(verification_id=u_id).first()
    except (ValueError, AttributeError):
        pass

    if not verif:
        try:
            verif = db.query(VerificationAttempt).filter(VerificationAttempt.verification_id == verification_id).first()
        except Exception:
            verif = None

    if not verif:
        raise HTTPException(status_code=404, detail="Verification attempt not found.")

    risk = verif.risk_assessment
    txn = verif.transaction
    cust = verif.customer
    return {
        "verification_id": str(verif.verification_id),
        "transaction_reference": txn.transaction_reference if txn else None,
        "customer_reference": cust.customer_reference if cust else None,
        "customer_name": cust.full_name if cust else None,
        "similarity_score": float(verif.similarity_score),
        "threshold_used": float(verif.threshold_used),
        "decision": verif.decision,
        "created_at": verif.created_at.isoformat(),
        "risk_assessment": {
            "overall_risk_score": float(risk.overall_risk_score),
            "risk_level": risk.risk_level,
            "factors": risk.risk_factors,
            "similarity_component": float(risk.similarity_component),
            "image_quality_component": float(risk.image_quality_component),
            "transaction_risk_component": float(risk.transaction_risk_component),
            "behavioral_component": float(risk.behavioral_component)
        } if risk else None
    }


# =============================================================================
# MODULE E: TRANSACTIONS
# =============================================================================
@app.get("/api/v1/transactions", tags=["Module E: Transaction Module"])
def list_transactions(db: Session = Depends(get_db)):
    """Lists banking transactions with status and verification history."""
    txns = db.query(Transaction).all()
    results = []
    for t in txns:
        results.append({
            "transaction_id": str(t.transaction_id),
            "transaction_reference": t.transaction_reference,
            "account_reference": t.account.account_reference,
            "customer_name": t.account.customer.full_name,
            "amount": float(t.amount),
            "currency": t.currency,
            "type": t.transaction_type,
            "status": t.status,
            "created_at": t.created_at.isoformat()
        })
    return {"transactions": results}


@app.post("/api/v1/transactions", tags=["Module E: Transaction Module"])
def create_transaction(payload: TransactionCreateRequest, db: Session = Depends(get_db)):
    """Creates a new banking transaction record."""
    acc = db.query(Account).filter_by(account_reference=payload.account_reference).first()
    if not acc:
        raise HTTPException(status_code=404, detail=f"Account '{payload.account_reference}' not found.")

    existing = db.query(Transaction).filter_by(transaction_reference=payload.transaction_reference).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"Transaction reference '{payload.transaction_reference}' already exists.")

    new_txn = Transaction(
        transaction_id=uuid.uuid4(),
        account_id=acc.account_id,
        transaction_reference=payload.transaction_reference,
        transaction_type=payload.transaction_type,
        amount=Decimal(str(payload.amount)),
        currency=payload.currency,
        status="PENDING"
    )
    db.add(new_txn)

    audit = AuditLog(
        audit_id=uuid.uuid4(),
        user_id=None,
        action="CREATE_TRANSACTION",
        entity_type="TRANSACTION",
        entity_id=new_txn.transaction_id,
        result="SUCCESS",
        request_reference=f"TXN-{uuid.uuid4().hex[:8].upper()}",
        details={"amount": float(payload.amount), "currency": payload.currency, "account": payload.account_reference}
    )
    db.add(audit)
    db.commit()

    return {
        "message": "Transaction created successfully",
        "transaction_id": str(new_txn.transaction_id),
        "transaction_reference": new_txn.transaction_reference,
        "amount": float(new_txn.amount),
        "currency": new_txn.currency,
        "status": new_txn.status
    }


# =============================================================================
# MODULE G: MANUAL REVIEW QUEUE
# =============================================================================
@app.post("/api/v1/verifications/{verification_id}/adjudicate", tags=["Module G: Manual Review Queue"])
@app.post("/api/v1/manual-reviews/{verification_id}/adjudicate", tags=["Module G: Manual Review Queue"])
def adjudicate_review(
    verification_id: str,
    payload: AdjudicateReviewRequest,
    db: Session = Depends(get_db)
):
    """Allows a compliance officer to approve or reject an escalated transaction."""
    service = BankingVerificationService(db_session=db)
    try:
        return service.adjudicate_manual_review(
            verification_id=verification_id,
            reviewer_username=payload.reviewer_username,
            decision=payload.decision.upper(),
            review_comment=payload.review_comment
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# =============================================================================
# MODULE H: AUDIT TRAIL
# =============================================================================
@app.get("/api/v1/audit/trail/{identifier}", tags=["Module H: Audit Module"])
def get_audit_trail(identifier: str, db: Session = Depends(get_db)):
    """Provides complete regulatory non-repudiation audit trail for transaction or verification."""
    # 1. Search by transaction_reference
    txn = db.query(Transaction).filter_by(transaction_reference=identifier).first()

    # 2. If not found, try searching by transaction_id
    if not txn:
        try:
            u_id = uuid.UUID(identifier)
            txn = db.query(Transaction).filter_by(transaction_id=u_id).first()
        except ValueError:
            pass

    # 3. If not found, try searching by verification_id
    if not txn:
        try:
            u_id = uuid.UUID(identifier)
            verif = db.query(VerificationAttempt).filter_by(verification_id=u_id).first()
            if verif:
                txn = verif.transaction
        except ValueError:
            pass

    if not txn:
        raise HTTPException(status_code=404, detail=f"No transaction or audit record found for identifier: {identifier}")

    cust = txn.account.customer
    verifications = []

    for v in txn.verification_attempts:
        risk = v.risk_assessment
        reviews = [{
            "review_id": str(r.review_id),
            "reviewer": r.reviewer.username,
            "decision": r.decision,
            "comment": r.review_comment,
            "reviewed_at": r.reviewed_at.isoformat()
        } for r in v.manual_reviews]

        related_entity_ids = [v.verification_id, txn.transaction_id] + [r.review_id for r in v.manual_reviews]
        logs = db.query(AuditLog).filter(
            AuditLog.entity_id.in_(related_entity_ids)
        ).order_by(AuditLog.timestamp.asc()).all()

        verifications.append({
            "verification_id": str(v.verification_id),
            "similarity_score": float(v.similarity_score),
            "decision": v.decision,
            "risk_assessment": {
                "overall_risk_score": float(risk.overall_risk_score),
                "risk_level": risk.risk_level,
                "factors": risk.risk_factors
            } if risk else None,
            "manual_reviews": reviews,
            "audit_logs": [{
                "action": l.action,
                "result": l.result,
                "timestamp": l.timestamp.isoformat(),
                "request_ref": l.request_reference
            } for l in logs]
        })

    return {
        "transaction_reference": txn.transaction_reference,
        "amount": float(txn.amount),
        "currency": txn.currency,
        "type": txn.transaction_type,
        "current_status": txn.status,
        "customer": {
            "customer_reference": cust.customer_reference,
            "full_name": cust.full_name
        },
        "verification_history": verifications
    }


# =============================================================================
# MODULE I: MODEL REGISTRY & BENCHMARKS
# =============================================================================
@app.get("/api/v1/models", tags=["Module I: Model Management"])
def list_models(db: Session = Depends(get_db)):
    """Lists registered neural network models, architectures, and evaluation metrics."""
    models = db.query(ModelVersion).all()
    results = []
    for m in models:
        results.append({
            "model_id": str(m.model_version_id),
            "name": m.model_name,
            "version": m.version,
            "architecture": m.architecture,
            "threshold": float(m.threshold),
            "status": m.status,
            "training_dataset": m.training_dataset,
            "performance_summary": m.performance_summary,
            "artifact_reference": m.artifact_reference
        })
    return {"models": results}


@app.get("/api/v1/models/benchmark", tags=["Module I: Model Management"])
def get_model_benchmark():
    """Returns measured test benchmarks across all synopsis candidate models on held-out test cohort."""
    bench_path = EVAL_BENCHMARK_PATH
    if not bench_path.exists():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Empirical benchmark artifacts are unavailable. Run evaluation pipeline to generate metrics."
        )

    try:
        with open(bench_path, "r") as f:
            data = json.load(f)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to parse benchmark artifact: {str(e)}"
        )

    # Validate that required candidate model tracks are present
    if "Track_A_Classical_Sklearn" not in data or "Track_B_Vision_Transformer" not in data:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Benchmark artifact is incomplete. Required candidate tracks not found."
        )

    response = {}
    for track_key in ["Track_A_Classical_Sklearn", "Track_A_Random_Forest", "Track_A_Logistic_Regression", "Track_B_Vision_Transformer"]:
        track_info = data.get(track_key)
        if not track_info or not isinstance(track_info, dict):
            continue
        entry = {}
        for metric_name in ["auc_roc", "eer", "accuracy", "far", "frr", "f1_score"]:
            if metric_name in track_info and track_info[metric_name] is not None:
                entry[metric_name] = round(float(track_info[metric_name]), 4)
        if "average_latency_ms" in track_info and track_info["average_latency_ms"] is not None:
            entry["average_latency_ms"] = round(float(track_info["average_latency_ms"]), 2)
        if "model_size_mb" in track_info and track_info["model_size_mb"] is not None:
            entry["model_size_mb"] = round(float(track_info["model_size_mb"]), 2)
        response[track_key] = entry

    return response


# =============================================================================
# MODULE J: DASHBOARD METRICS
# =============================================================================
@app.get("/api/v1/dashboard/metrics", tags=["Module J: Dashboard Analytics"])
def get_dashboard_metrics(db: Session = Depends(get_db)):
    """Provides operational statistics for the executive dashboard."""
    total_verif = db.query(VerificationAttempt).count()
    verified = db.query(VerificationAttempt).filter_by(decision="VERIFIED").count()
    rejected = db.query(VerificationAttempt).filter_by(decision="REJECTED").count()
    manual = db.query(VerificationAttempt).filter_by(decision="MANUAL_REVIEW").count()

    low_risk = db.query(RiskAssessment).filter_by(risk_level="LOW").count()
    med_risk = db.query(RiskAssessment).filter_by(risk_level="MEDIUM").count()
    high_risk = db.query(RiskAssessment).filter_by(risk_level="HIGH").count()

    active_model = db.query(ModelVersion).filter_by(status="PRODUCTION").first() or db.query(ModelVersion).first()

    # Retrieve measured latency from benchmark artifact if available (no hardcoded fallback)
    measured_latency = None
    bench_file = EVAL_BENCHMARK_PATH
    if bench_file.exists():
        try:
            with open(bench_file, "r") as f:
                bdata = json.load(f)
                vit_data = bdata.get("Track_B_Vision_Transformer", {})
                if "average_latency_ms" in vit_data:
                    measured_latency = round(float(vit_data["average_latency_ms"]), 2)
        except Exception:
            measured_latency = None

    return {
        "summary": {
            "total_verifications": total_verif,
            "verified_count": verified,
            "rejected_count": rejected,
            "manual_review_count": manual,
            "pass_rate_pct": round(verified / total_verif * 100, 1) if total_verif > 0 else 0.0,
            "rejection_rate_pct": round(rejected / total_verif * 100, 1) if total_verif > 0 else 0.0
        },
        "risk_distribution": {
            "low": low_risk,
            "medium": med_risk,
            "high": high_risk
        },
        "active_model": {
            "name": active_model.model_name if active_model else "HF_Vision_Transformer",
            "version": active_model.version if active_model else "v1.0.0",
            "threshold": float(active_model.threshold) if active_model else 0.7313
        },
        "average_inference_latency_ms": measured_latency
    }

