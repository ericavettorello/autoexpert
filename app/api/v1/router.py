from fastapi import APIRouter

from app.api.v1.endpoints.auth import router as auth_router
from app.api.v1.endpoints.case_logs import router as case_logs_router
from app.api.v1.endpoints.cases import router as cases_router
from app.api.v1.endpoints.documents import router as documents_router
from app.api.v1.endpoints.files import router as files_router
from app.api.v1.endpoints.logs import router as logs_router
from app.api.v1.endpoints.process import router as process_router
from app.api.v1.endpoints.results import router as results_router

router = APIRouter()
router.include_router(auth_router)
router.include_router(logs_router)
router.include_router(process_router)
router.include_router(case_logs_router)   # /cases/{case_id}/process
router.include_router(results_router)   # /cases/{case_id}/result, /cases/{case_id}/export/docx
router.include_router(cases_router)
router.include_router(documents_router)
router.include_router(files_router)
