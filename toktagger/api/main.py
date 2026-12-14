import logging
import os

# Ray (>=2.43) detects when the driver is launched under `uv` and re-runs its
# worker processes via `uv run`. That re-resolves the project environment
# WITHOUT the optional `models` extra, so workers crash with
# `ModuleNotFoundError: No module named 'ray'`. Disable the behaviour so workers
# inherit the driver's interpreter (which has ray/torch). Must be set before
# `import ray`, as Ray reads this flag at import time. setdefault so an operator
# can still opt back in explicitly.
os.environ.setdefault("RAY_ENABLE_UV_RUN_RUNTIME_ENV", "0")

import asyncio
import contextlib
import pathlib
import signal
import sys
import tempfile
from urllib.parse import urlparse

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from toktagger.api import config
from toktagger.api.auth import oidc
from toktagger.api.auth.core import get_internal_token, get_signing_secret
from toktagger.api.core.data_loaders import LoaderRegistry
from toktagger.api.core.shot_poller import run_shot_poller
from toktagger.api.crud.utils import backfill_project_signal_names
from toktagger.api.crud.db import LockTimeoutError, MongoDBClient
from toktagger.api.models import models_dependencies_installed
from toktagger.api.routers.mcp import (
    router as mcp_disabled_router,
    mcp_dependencies_installed,
)
from toktagger.api.routers.annotations import router as annotations_router
from toktagger.api.routers.annotators import router as annotators_router
from toktagger.api.routers.auth import router as auth_router
from toktagger.api.routers.base import router as base_router, spa_router
from toktagger.api.routers.data import router as data_router
from toktagger.api.routers.meta import router as meta_router
from toktagger.api.routers.models import router as models_router
from toktagger.api.routers.paths import router as paths_router
from toktagger.api.routers.projects import router as projects_router
from toktagger.api.routers.samples import router as samples_router
from toktagger.api.routers.users import router as users_router

# Only import large packages if models dependencies installed
if models_dependencies_installed():
    import ray
    from toktagger.api.models.base import (
        ActorRegistry,
        ModelRegistry,
        WorkerRegistry,
    )

if mcp_dependencies_installed():
    from fastmcp import FastMCP
    from fastmcp.server.providers.openapi import RouteMap, MCPType
    from fastmcp.utilities.lifespan import combine_lifespans

    from toktagger.api.routers.mcp import INSTRUCTIONS, forward_mcp_authorization


async def lock_timeout_handler(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=409,
        content={"detail": "Another request is changing this resource. Try again."},
    )


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    db_name = "annotate_db"

    app.state.db_client = MongoDBClient(
        str(config.settings.database.mongo_url),
        db_name,
        str(config.settings.server.cache_dir),
    )
    app.state.project = None

    if (
        config.settings.auth.provider == "canaille"
        and not config.settings.auth.issuer_url
    ):
        raise RuntimeError(
            "auth.provider=canaille requires launching via `toktagger` or run.py; "
            "for a standalone ASGI deployment set auth.provider=oidc"
        )
    app.state.idp = oidc.IdentityProvider(config.settings.auth)
    await app.state.idp.connect()

    async with app.state.db_client.lock("signal-names-backfill", ttl=300, timeout=60):
        await backfill_project_signal_names(app.state.db_client)

    shot_poller = (
        asyncio.create_task(run_shot_poller(app.state.db_client))
        if config.settings.polling.enabled
        else None
    )

    try:
        yield
    finally:
        if shot_poller:
            shot_poller.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await shot_poller
        await app.state.db_client.client.close()

    # Tear down the Ray cluster we started so its raylet/worker processes don't
    # outlive the server on a graceful shutdown (Ctrl-C / SIGTERM). Guarded so
    # the `ray` global is only touched when models deps are installed.
    if models_dependencies_installed() and ray.is_initialized():
        ray.shutdown()


# Ray places detached actors in an anonymous, per-driver namespace unless one
# is given explicitly - each `ray.init()` call (i.e. each uvicorn worker)
# would otherwise get its own anonymous namespace and be unable to see named
# actors (WorkerModelRegistry, TaskRegistry, per-model actors) created by
# other workers, even when all workers share the same underlying cluster.
RAY_NAMESPACE = "toktagger"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
# On Windows, uvicorn stops workers with SIGBREAK, and ray.init() replaces that handler, not SIGTERM.
SHUTDOWN_SIGNAL = signal.SIGBREAK if sys.platform == "win32" else signal.SIGTERM

logger = logging.getLogger(__name__)


def _ray_runtime_env() -> dict:
    env_vars = {
        "API_URL": f"http://{config.settings.server.host}:{config.settings.server.port}",
        "MODEL_STORAGE": str(config.settings.models.cache_dir),
        "API_TOKEN": get_internal_token(),
        "MODELS_SAFETENSORS_ONLY": str(config.settings.models.load_safetensors_only),
    }
    # Only forwarded when configured - the Gitlab loader treats absence as
    # "Gitlab loading not set up" rather than as an empty credential.
    if gitlab_url := config.settings.models.gitlab_url:
        env_vars["MODELS_GITLAB_URL"] = gitlab_url
    if gitlab_token := config.settings.models.gitlab_token:
        env_vars["MODELS_GITLAB_TOKEN"] = gitlab_token
    return {"env_vars": env_vars}


def start_ray_head() -> None:
    """Start a new Ray cluster head node.

    Call this once, in the parent process, before spawning uvicorn workers -
    each worker then attaches to this cluster (see `run_server`) instead
    of independently starting its own.
    """
    num_gpus = None
    # ALlow the user to force overriding of number of GPUs available
    # This is so that eg Mac can work correctly
    if (
        config.settings.models.force_num_gpus
        and config.settings.models.max_gpu_actors is not None
    ):
        print("Warning: Overriding automatically detected GPU availablity!")
        num_gpus = config.settings.models.max_gpu_actors

    ray.init(
        num_gpus=num_gpus,
        namespace=RAY_NAMESPACE,
        ignore_reinit_error=True,
        include_dashboard=False,
        runtime_env=_ray_runtime_env(),
    )


def warn_if_insecure() -> None:
    """Warn when the public URL uses plain HTTP on a host other than localhost."""
    public_url = urlparse(config.settings.public_url)
    if public_url.scheme == "http" and public_url.hostname not in LOCAL_HOSTS:
        logger.warning(
            "public_url %s uses plain HTTP. Use HTTPS for any deployment that is not on localhost.",
            config.settings.public_url,
        )


def run_server(host: str, port: int, workers: int, reload: bool) -> None:
    """Launch the app under uvicorn with the given number of worker processes.

    With several workers, starts a single shared Ray cluster head node up front
    (if models are installed) and points workers at it via RAY_ADDRESS, since
    each worker attaching independently would otherwise bootstrap its own
    separate cluster.
    """
    if workers > 1:
        if reload:
            logger.warning("reload is ignored when workers > 1")
            reload = False
        if models_dependencies_installed():
            os.environ["TOKTAGGER_INTERNAL_TOKEN"] = get_internal_token()
            start_ray_head()
            os.environ["RAY_ADDRESS"] = "auto"

    try:
        uvicorn.run(
            "toktagger.api.cli:create_app",
            factory=True,
            host=host,
            port=port,
            workers=workers,
            reload=reload,
            forwarded_allow_ips=config.settings.server.forwarded_allow_ips,
            timeout_graceful_shutdown=config.settings.server.shutdown_timeout,
            timeout_worker_healthcheck=config.settings.server.healthcheck_timeout,
        )
    finally:
        if models_dependencies_installed() and ray.is_initialized():
            ray.shutdown()


class Server:
    def __init__(self):
        self.frontend_path = pathlib.Path(__file__).parent / "static"
        self.testing_mode = False

    def _setup_ray(self):
        # If RAY_ADDRESS is set, a Ray cluster head node was already started
        # elsewhere (see start_ray_head/run_server) - attach to it
        # instead of starting a new one. Ray forbids passing num_cpus/num_gpus
        # when connecting to an existing cluster, so that config only applies
        # to start_ray_head().
        # ray.init() replaces uvicorn's shutdown handler, which breaks graceful worker shutdown
        uvicorn_shutdown_handler = signal.getsignal(SHUTDOWN_SIGNAL)
        if "RAY_ADDRESS" in os.environ:
            ray.init(
                namespace=RAY_NAMESPACE,
                ignore_reinit_error=True,
                include_dashboard=False,
                runtime_env=_ray_runtime_env(),
            )
        else:
            start_ray_head()
        signal.signal(SHUTDOWN_SIGNAL, uvicorn_shutdown_handler)

        # Detect available resources
        cluster_resources = ray.cluster_resources()
        cpus_available = int(cluster_resources.get("CPU", 0))
        gpus_available = int(cluster_resources.get("GPU", 0))

        if not cpus_available:
            raise RuntimeError("Ray failed to detect any CPUs!")

        max_gpu_actors = (
            config.settings.models.max_gpu_actors
            if config.settings.models.max_gpu_actors is not None
            else gpus_available
        )

        max_actors = (
            config.settings.models.max_actors
            if config.settings.models.max_actors is not None
            else cpus_available
        )

        if max_gpu_actors > gpus_available:
            raise RuntimeError("More GPU actors requested than hardware supports!")

        if max_actors > cpus_available + gpus_available:
            raise RuntimeError(
                "More model actors requested than the detected hardware supports!"
            )

        # Create a ray actor for use as a model registry. Multiple uvicorn
        # workers call _setup_ray() concurrently on startup, so the
        # get_actor/create pair below is not atomic - guard the create
        # against losing that race.
        try:
            ray.get_actor("WorkerModelRegistry")
        except ValueError:
            try:
                WorkerRegistry.options(
                    name="WorkerModelRegistry", lifetime="detached"
                ).remote(ModelRegistry._registry)
            except ray.exceptions.ActorAlreadyExistsError:
                pass
        # And one for use as a dataloader registry
        try:
            ray.get_actor("WorkerLoaderRegistry")
        except ValueError:
            try:
                WorkerRegistry.options(
                    name="WorkerLoaderRegistry", lifetime="detached"
                ).remote(LoaderRegistry._registry)
            except ray.exceptions.ActorAlreadyExistsError:
                pass

        # Create a ray actor for use as the shared task/actor registry, so
        # max_actors/max_gpu_actors limits and in-flight task IDs are tracked
        # cluster-wide rather than independently per uvicorn worker.
        try:
            ray.get_actor("TaskRegistry")
        except ValueError:
            try:
                ActorRegistry.options(name="TaskRegistry", lifetime="detached").remote(
                    max_actors=max_actors,
                    max_gpu_actors=max_gpu_actors,
                )
            except ray.exceptions.ActorAlreadyExistsError:
                pass
        self.app.state.task_registry = ray.get_actor("TaskRegistry")

    def _setup_app(self):
        # Check cache dirs are in /tmp if testing mode enabled
        if self.testing_mode:
            # Resolve symlinks, since on macOS /var is a link to /private/var
            tempdir = pathlib.Path(tempfile.gettempdir()).resolve()
            if (
                tempdir not in config.settings.models.cache_dir.resolve().parents
                or tempdir not in config.settings.server.cache_dir.resolve().parents
            ):
                raise ValueError(
                    "In testing mode, cache directories must be in temp directory!"
                )

        self.app = FastAPI(lifespan=lifespan)

        self.app.include_router(auth_router)
        self.app.include_router(users_router)
        self.app.include_router(annotations_router)
        self.app.include_router(data_router)
        self.app.include_router(models_router)
        self.app.include_router(projects_router)
        self.app.include_router(samples_router)
        self.app.include_router(annotators_router)
        self.app.include_router(paths_router)
        self.app.include_router(meta_router)
        self.app.include_router(base_router)

        if config.settings.server.mcp_enabled:
            if not mcp_dependencies_installed():
                raise RuntimeError(
                    "MCP server enabled in config, but optional dependencies not installed! Install toktagger[mcp]"
                )
            self._mcp_app = FastMCP.from_fastapi(
                self.app,
                name="toktagger",
                instructions=INSTRUCTIONS,
                httpx_client_kwargs={
                    "event_hooks": {"request": [forward_mcp_authorization]}
                },
                route_maps=[
                    # Tagged routers turned into tools
                    RouteMap(
                        pattern=r"/.*",
                        tags={"MCP"},
                        mcp_type=MCPType.TOOL,
                    ),
                    # Routers without MCP tag are excluded
                    RouteMap(
                        pattern=r".*",
                        mcp_type=MCPType.EXCLUDE,
                    ),
                ],
            )

            mcp_http_app = self._mcp_app.http_app("/")
            self.app.router.lifespan_context = combine_lifespans(
                self.app.router.lifespan_context, mcp_http_app.lifespan
            )
            self.app.mount("/mcp", mcp_http_app)
        else:
            self._mcp_app = None
            self.app.include_router(mcp_disabled_router)

        self.app.add_exception_handler(LockTimeoutError, lock_timeout_handler)

        self.app.add_middleware(
            CORSMiddleware,
            allow_origins=config.settings.server.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
        cookie_secure = config.settings.auth.cookie_secure
        self.app.add_middleware(
            SessionMiddleware,
            secret_key=get_signing_secret(),
            session_cookie="tt_oidc_flow",
            path="/auth",
            same_site="lax",
            https_only=(
                config.settings.public_url.startswith("https://")
                if cookie_secure is None
                else cookie_secure
            ),
            max_age=600,
        )

        # Static front end files
        self.app.state.index_file = self.frontend_path / "index.html"
        self.app.state.testing_mode = self.testing_mode
        self.app.mount(
            "/assets",
            StaticFiles(directory=self.frontend_path / "assets"),
            name="assets",
        )

        # Keep the SPA catch-all after API routes and mounted applications.
        self.app.include_router(spa_router)

    def run(self):
        """Launch the TokTagger server using the host/port from configuration."""
        self._setup_app()
        # Setup ray if required
        if models_dependencies_installed():
            self._setup_ray()
        uvicorn.run(
            self.app,
            host=config.settings.server.host,
            port=config.settings.server.port,
            forwarded_allow_ips=config.settings.server.forwarded_allow_ips,
        )
