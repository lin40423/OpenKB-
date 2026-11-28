"""Global-config REST endpoints (GET/PATCH /api/v1/config).

An APIRouter (sibling of api_graph.py / api_output.py) so api.py stays under the
per-file line gate (tests/test_file_size.py). Global writes are serialized by
save_global_config's own lock (openkb/config.py), NOT the per-KB mutation lock,
so these endpoints need no create_app closure and extract cleanly.
"""

from __future__ import annotations

import os
import time
from urllib.parse import urlparse

import httpx
from dotenv import dotenv_values
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool

from openkb import config as _config_module
from openkb.api_config import apply_global_config_patch, read_global_config
from openkb.api_helpers import require_bearer_token
from openkb.api_models import (
    FetchModelsRequest,
    FetchModelsResponse,
    GlobalConfigPatchRequest,
    GlobalConfigResponse,
    TestConnectionRequest,
    TestConnectionResponse,
)

config_router = APIRouter()


def _resolve_fetch_credentials(
    request: FetchModelsRequest,
) -> tuple[str | None, str | None]:
    """Resolve (api_key, api_base) from request overrides -> KB .env -> global .env -> env."""
    api_key = request.api_key.get_secret_value().strip() if request.api_key else ""
    api_base = (request.openai_api_base or "").strip()

    env_sources: list[dict[str, str | None]] = []
    if request.kb:
        kb_dir = _config_module.resolve_kb_alias(request.kb)
        if kb_dir is not None:
            kb_env = kb_dir / ".env"
            if kb_env.exists():
                env_sources.append(dict(dotenv_values(str(kb_env))))

    global_env = _config_module.GLOBAL_CONFIG_DIR / ".env"
    if global_env.exists():
        env_sources.append(dict(dotenv_values(str(global_env))))

    if not api_key:
        for src in env_sources:
            val = (src.get("LLM_API_KEY") or src.get("OPENAI_API_KEY") or "").strip()
            if val:
                api_key = val
                break
    if not api_key:
        api_key = (os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()

    if not api_base:
        for src in env_sources:
            val = (src.get("OPENAI_API_BASE") or "").strip()
            if val:
                api_base = val
                break
    if not api_base:
        api_base = (os.environ.get("OPENAI_API_BASE") or "").strip()

    return (api_key or None), (api_base or None)


def _candidate_model_urls(base_url: str) -> list[str]:
    cleaned = base_url.rstrip("/")
    if cleaned.endswith("/models"):
        return [cleaned]
    parsed = urlparse(cleaned)
    path = parsed.path.rstrip("/")
    if path.endswith("/v1") or "/v1/" in path:
        return [f"{cleaned}/models"]
    return [f"{cleaned}/v1/models", f"{cleaned}/models"]


def _extract_model_ids(payload: object) -> list[str]:
    ids: list[str] = []
    if isinstance(payload, dict):
        items = payload.get("data")
        if not isinstance(items, list):
            items = payload.get("models")
        if isinstance(items, list):
            for item in items:
                if isinstance(item, str) and item.strip():
                    ids.append(item.strip())
                elif isinstance(item, dict):
                    mid = item.get("id") or item.get("name") or item.get("model")
                    if isinstance(mid, str) and mid.strip():
                        ids.append(mid.strip())
    elif isinstance(payload, list):
        for item in payload:
            if isinstance(item, str) and item.strip():
                ids.append(item.strip())
            elif isinstance(item, dict):
                mid = item.get("id") or item.get("name") or item.get("model")
                if isinstance(mid, str) and mid.strip():
                    ids.append(mid.strip())
    return sorted(set(ids))


@config_router.get("/api/v1/config", response_model=GlobalConfigResponse)
async def global_config_get(
    _: None = Depends(require_bearer_token),
) -> GlobalConfigResponse:
    return read_global_config()


@config_router.patch("/api/v1/config", response_model=GlobalConfigResponse)
async def global_config_patch(
    request: GlobalConfigPatchRequest,
    _: None = Depends(require_bearer_token),
) -> GlobalConfigResponse:
    # apply_global_config_patch acquires a blocking portalocker flock; run it in
    # a threadpool so the async event loop is not frozen under lock contention
    # (matches the /init endpoint's run_in_threadpool offload in api.py). The
    # read path below holds no lock, so it stays on the event loop.
    await run_in_threadpool(apply_global_config_patch, request)
    return read_global_config()


@config_router.post("/api/v1/models", response_model=FetchModelsResponse)
async def list_provider_models(
    request: FetchModelsRequest,
    _: None = Depends(require_bearer_token),
) -> FetchModelsResponse:
    api_key, api_base = _resolve_fetch_credentials(request)
    effective_base = api_base or "https://api.openai.com/v1"
    uses_custom_base = bool(
        api_base and urlparse(api_base).netloc.lower() not in ("api.openai.com", "")
    )
    if not api_key and not uses_custom_base:
        raise HTTPException(
            status_code=400,
            detail="Please enter or save an API Key before fetching models.",
        )

    headers: dict[str, str] = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    last_error = "Unable to fetch models from provider."
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        for url in _candidate_model_urls(effective_base):
            try:
                resp = await client.get(url, headers=headers)
            except httpx.HTTPError as exc:
                last_error = f"Request failed ({url}): {exc}"
                continue

            if resp.status_code >= 400:
                snippet = resp.text.strip()[:200]
                last_error = f"HTTP {resp.status_code} from {url}: {snippet}"
                if resp.status_code in (404, 405):
                    continue
                raise HTTPException(status_code=502, detail=last_error)

            try:
                payload = resp.json()
            except ValueError as exc:
                last_error = f"Invalid JSON from {url}: {exc}"
                continue

            models = _extract_model_ids(payload)
            return FetchModelsResponse(models=models, uses_custom_base=uses_custom_base)

    raise HTTPException(status_code=502, detail=last_error)


def _run_connection_probe(
    model: str,
    api_key: str | None,
    api_base: str | None,
) -> TestConnectionResponse:
    import litellm

    def _try_once(m: str, base: str | None) -> tuple[bool, int, str]:
        t0 = time.perf_counter()
        kwargs: dict[str, object] = {
            "model": m,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 5,
            "timeout": 20,
        }
        if api_key:
            kwargs["api_key"] = api_key
        if base:
            kwargs["api_base"] = base
        try:
            litellm.completion(**kwargs)
            elapsed = int((time.perf_counter() - t0) * 1000)
            return True, elapsed, "OK"
        except Exception as exc:
            elapsed = int((time.perf_counter() - t0) * 1000)
            return False, elapsed, f"{type(exc).__name__}: {str(exc).strip()[:240]}"

    ok, latency, err = _try_once(model, api_base)
    if ok:
        return TestConnectionResponse(ok=True, message="Connection succeeded.", latency_ms=latency)

    # Auto-diagnose common relay misconfigurations: missing /v1 or missing openai/ prefix.
    suggested_base: str | None = None
    suggested_model: str | None = None

    needs_v1 = False
    if api_base:
        cleaned = api_base.rstrip("/")
        path = urlparse(cleaned).path.rstrip("/")
        if not (path.endswith("/v1") or "/v1/" in path):
            needs_v1 = True
            candidate_base = f"{cleaned}/v1"
        else:
            candidate_base = api_base
    else:
        candidate_base = None

    uses_custom_base = bool(
        api_base and urlparse(api_base).netloc.lower() not in ("api.openai.com", "")
    )
    candidate_model = (
        f"openai/{model}" if (uses_custom_base and not model.startswith("openai/")) else model
    )

    if needs_v1 or candidate_model != model:
        ok2, latency2, _ = _try_once(candidate_model, candidate_base)
        if ok2:
            if needs_v1 and candidate_base:
                suggested_base = candidate_base
            if candidate_model != model:
                suggested_model = candidate_model
            return TestConnectionResponse(
                ok=False,
                message=err,
                latency_ms=latency2,
                suggested_api_base=suggested_base,
                suggested_model=suggested_model,
            )

    return TestConnectionResponse(ok=False, message=err, latency_ms=latency)


@config_router.post("/api/v1/test-connection", response_model=TestConnectionResponse)
async def test_connection_endpoint(
    request: TestConnectionRequest,
    _: None = Depends(require_bearer_token),
) -> TestConnectionResponse:
    cred_req = FetchModelsRequest(
        kb=request.kb,
        api_key=request.api_key,
        openai_api_base=request.openai_api_base,
    )
    api_key, api_base = _resolve_fetch_credentials(cred_req)

    model = (request.model or "").strip()
    if not model:
        if request.kb:
            kb_dir = _config_module.resolve_kb_alias(request.kb)
            if kb_dir is not None:
                model = str(_config_module.resolve_effective_config(kb_dir)[0].get("model") or "")
        if not model:
            model = str(read_global_config().model)

    if not model:
        raise HTTPException(status_code=400, detail="Model name is required.")

    return await run_in_threadpool(_run_connection_probe, model, api_key, api_base)


