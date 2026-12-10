from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .config import settings
from .db import init_db
from .routes import router

@asynccontextmanager
async def lifespan(app:FastAPI):
    init_db()
    yield

app=FastAPI(title=settings.app_name,version="0.2.0",lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=settings.allowed_origins,allow_credentials=True,
  allow_methods=["GET","POST"],allow_headers=["Authorization","Content-Type"])
app.include_router(router)

@app.get("/health")
async def health():
    return {"status":"ok","service":"omnigrid-api","version":"0.2.0"}
