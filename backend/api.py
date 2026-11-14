"""同步分析接口；分析过程由 analysis 模块实现。"""

from fastapi import APIRouter

from .analysis import (
    AnalysisRequest, AnalysisResponse, DiagnosisRequest, DiagnosisResponse,
    analyze_segments, diagnose_quote,
)


router = APIRouter()


@router.post("/api/diagnose")
def diagnose(request: DiagnosisRequest) -> DiagnosisResponse:
    return diagnose_quote(request)


@router.post("/api/analyze", response_model_exclude_none=True)
def analyze(request: AnalysisRequest) -> AnalysisResponse:
    return analyze_segments(request)
