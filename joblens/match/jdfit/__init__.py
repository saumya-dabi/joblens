"""JD Fit Engine: explainable Stage 3 rerank (requirements, evidence-cited credit, must-have cap)."""

from joblens.match.jdfit.engine import Analysis, Requirement, analyse, fabrication_check, score_requirements
from joblens.match.jdfit.lines import ResumeLine, resume_lines, resume_sha256
from joblens.match.jdfit.rerank import FitResult, purge_rerank_cache, rerank

__all__ = [
    "Analysis",
    "FitResult",
    "Requirement",
    "ResumeLine",
    "analyse",
    "fabrication_check",
    "purge_rerank_cache",
    "rerank",
    "resume_lines",
    "resume_sha256",
    "score_requirements",
]
