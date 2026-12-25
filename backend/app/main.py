from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db.seed import init_and_seed
from app.routers import auth, commerce


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_and_seed()
    yield


app = FastAPI(
    title="Twiggy Genie API",
    description="Twiggy Commerce API, Remote MCP Server (/mcp), and Genie Agent",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(commerce.router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "twiggy-genie"}
