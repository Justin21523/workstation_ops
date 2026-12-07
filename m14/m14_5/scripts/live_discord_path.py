"""Direct call of execute_review_command(source=<src>) against the LIVE db session factory (read-only URI); no app, no Discord, no writes
(the gate raises before anything is written).  usage: live_discord_path.py <candidate_id> <source> [force]"""
import asyncio, json, sys, uuid
sys.path.insert(0, "/mnt/c/ai_projects/minimax-h3-comfyui/backend/src")
from types import SimpleNamespace
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from h3_studio.production.review_command_service import QcGateError, execute_review_command
from h3_studio.production.review_evidence import ReviewEvidence
cid, source = uuid.UUID(sys.argv[1]), sys.argv[2]; force = len(sys.argv) > 3
engine = create_engine("sqlite:///file:/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db?mode=ro&uri=true")
req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_factory=sessionmaker(engine))))
ev = ReviewEvidence(candidate_id=str(cid), ending_confirmation="MATCHES_PLANNED")
try:
    asyncio.run(execute_review_command(req, cid, action="approve", review_evidence=ev, source=source, qc_force=force, qc_force_reason="should not work" if force else None))
    print(json.dumps({"source": source, "force": force, "result": "NOT_BLOCKED"})); sys.exit(1)
except QcGateError as e:
    print(json.dumps({"source": source, "force": force, "result": "BLOCKED", "code": e.code, "message": str(e)}, ensure_ascii=False))
