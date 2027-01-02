from fastapi import FastAPI

from integration.shared.documents.router import router as documents_router

app = FastAPI(title="Shared API")

app.include_router(documents_router, prefix="/shared")
