from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db.seed import init_and_seed
from app.mcp_server.server import create_mcp_asgi_app, mcp_server
from app.routers import auth, chat, commerce, group

# Build Streamable HTTP MCP ASGI app once so session_manager is initialized before lifespan
mcp_asgi_app = create_mcp_asgi_app()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_and_seed()
    async with mcp_server.session_manager.run():
        yield


app = FastAPI(
    title="Twiggy Genie API",
    description="Twiggy Commerce API, Remote MCP Server (/mcp), Genie Agent, and Group Orders",
    version="0.4.0",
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
app.include_router(chat.router)
app.include_router(group.router)


@app.get("/")
def root():
    return {
        "service": "Twiggy Genie API",
        "status": "ok",
        "docs": "/docs",
        "health": "/health",
        "mcp_endpoint": "/mcp",
        "eval_token_endpoint": "POST /api/eval/token",
    }


@app.get("/health")
def health():
    return {"status": "ok", "service": "twiggy-genie", "mcp_endpoint": "/mcp"}


# Mount MCP Streamable HTTP app at root so exact path "/mcp" handles requests with zero 307 redirects
app.mount("/", mcp_asgi_app)
