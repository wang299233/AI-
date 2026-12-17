from fastapi import APIRouter, HTTPException, Depends
from services.session_service import load_session_data_raw
from services.trace import requirements, runs, revision


def exists(sid: str):
    try:
        load_session_data_raw(sid)
    except KeyError as exc:
        raise HTTPException(404, "方案不存在") from exc


router = APIRouter(prefix="/api/trace/{sid}", tags=["trace"], dependencies=[Depends(exists)])


@router.get("")
def overview(sid: str, job_id: str | None = None):
    try:
        return runs.view(sid, job_id)
    except KeyError as exc:
        raise HTTPException(404,"检查记录不存在") from exc


@router.get("/history")
def history(sid: str):
    return requirements.read(sid, True)


@router.post("/requirements")
def change(sid: str, request: requirements.Change):
    try:
        return requirements.change(sid, request)
    except ValueError as exc:
        raise HTTPException(400,"需求内容不符合格式" if hasattr(exc,"errors") else str(exc)) from exc


@router.post("/ignore")
def ignore(sid: str, request: revision.Ignore):
    return revision.ignore(sid,request)


@router.post("/preview")
async def preview(sid: str, request: revision.Preview):
    return await revision.preview(sid,request)


@router.post("/apply/{token}")
def apply(sid: str, token: str):
    return revision.apply(sid,token)
