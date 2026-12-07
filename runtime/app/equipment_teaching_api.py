"""Draft-only teaching API, shared by GUI clients and external agents."""
from fastapi import APIRouter, HTTPException
from pydantic import Field
from typing import Literal
from app.llm_connections import EndpointRecord

from utils.equipment_skill_teaching import Scenario, Coaching, StrictModel, TeachingStore


class TeachingEndpoint(EndpointRecord):
    protocol: Literal['openai', 'ollama'] = 'openai'
    context_tokens: int = Field(default=65536, ge=16384, le=262144)
    thinking: bool = False
    max_output_tokens: int = Field(default=8000, ge=1024, le=32768)


class CreateSession(StrictModel):
    scenario: Scenario
    reference: dict | None = None


class CoachRequest(StrictModel):
    expected_revision: int = Field(ge=1, strict=True)
    coaching: Coaching


class GenerateRequest(StrictModel):
    expected_revision: int = Field(ge=1, strict=True)
    target: str = Field(min_length=1, max_length=96)


def create_router(store: TeachingStore, generate, targets, compose=None):
    router = APIRouter(prefix='/api/equipment/teaching')

    def invalid(exc):
        text = str(exc)
        code = 409 if 'revision conflict' in text else 404 if 'not found' in text else 422
        return HTTPException(code, {'code': 'TEACHING_CONTRACT_ERROR', 'message': text})

    @router.get('/targets')
    def get_targets():
        return {'targets': targets(), 'fallback_allowed': False, 'non_actuating': True}

    @router.post('/sessions', status_code=201)
    def create(body: CreateSession):
        return store.create(body.scenario, reference=body.reference)

    @router.get('/sessions')
    def sessions():
        return {'sessions': store.list_sessions()}

    @router.get('/sessions/{session_id}')
    def get(session_id: str):
        try: return store.get(session_id)
        except ValueError as exc: raise invalid(exc) from exc

    @router.get('/sessions/{session_id}/source')
    def source(session_id: str):
        try: return store.source(session_id).model_dump()
        except ValueError as exc: raise invalid(exc) from exc

    @router.post('/sessions/{session_id}/coach')
    def coach(session_id: str, body: CoachRequest):
        try: return store.coach(session_id, body.expected_revision, body.coaching.model_dump())
        except ValueError as exc: raise invalid(exc) from exc

    @router.post('/sessions/{session_id}/generate')
    async def propose(session_id: str, body: GenerateRequest):
        if body.target not in {target['id'] for target in targets()}:
            raise HTTPException(422, 'Unknown authoring target; no fallback used.')
        try:
            return await store.generate(session_id, body.expected_revision,
                lambda prompt: generate(body.target, prompt))
        except ValueError as exc:
            raise invalid(exc) from exc
        except Exception as exc:
            # Credentials or provider request details must not escape in error text.
            raise HTTPException(503, {'code': 'TEACHING_MODEL_FAILED',
                'error_type': type(exc).__name__, 'fallback_used': False}) from exc

    @router.get('/sessions/{session_id}/attempts/{attempt_id}')
    def result(session_id: str, attempt_id: str):
        try: return store.result(session_id, attempt_id)
        except ValueError as exc: raise invalid(exc) from exc

    @router.get('/sessions/{session_id}/attempts/{attempt_id}/flow-preview')
    def preview(session_id: str, attempt_id: str):
        if compose is None: raise HTTPException(501, 'No Skill binding adapter installed.')
        try:
            result = store.result(session_id, attempt_id)
            if result['stale']: raise HTTPException(409, 'Teaching draft is stale.')
            if not result['evaluation']['contract_valid']:
                raise HTTPException(422, 'Draft failed the authoring contract.')
            return compose(store.source(session_id).profile_id, result)
        except ValueError as exc: raise invalid(exc) from exc

    return router
