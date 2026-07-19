from pydantic import BaseModel


class ReviewMaintenanceStats(BaseModel):
    job_count: int
    evidence_run_count: int
    finding_count: int
    waiver_count: int
    cleanup_eligible_job_count: int
    cleanup_eligible_evidence_run_count: int
    keep_runs_per_snapshot: int
    job_retention_days: int
    evidence_retention_days: int
