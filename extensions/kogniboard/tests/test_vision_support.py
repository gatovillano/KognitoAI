"""Visión en el motor nativo: detección de soporte y adjunto de imágenes."""
import asyncio
from types import SimpleNamespace

import pytest

from backend import orchestrator
from backend.orchestrator import (
    _check_vision_support,
    _ensure_vision_support,
    _prepare_attachments_and_image,
)


def _llm(model_name=None, inner=None):
    return SimpleNamespace(model=model_name, model_name=model_name, inner=inner)


@pytest.mark.parametrize(
    "model",
    [
        "qwen3-vl-32b",
        "openrouter/qwen/qwen3-vl-32b",
        "meta-llama/llama-4-scout",
        "x-ai/grok-4",
        "google/gemini-2.5-flash",
        "anthropic/claude-sonnet-4.5",
    ],
)
def test_vision_models_not_missed_by_heuristic(model):
    supports, label = _check_vision_support(None, _llm(model))
    assert supports, label
    assert label == model


def test_text_only_model_has_no_vision():
    supports, label = _check_vision_support(None, _llm("deepseek-chat"))
    assert not supports
    assert label == "deepseek-chat"


def test_vision_detected_through_cache_wrapper_inner():
    wrapped = _llm(inner=_llm("qwen3-vl-32b"))
    wrapped.model = None
    wrapped.model_name = None
    supports, label = _check_vision_support(None, wrapped)
    assert supports
    assert label == "qwen3-vl-32b"


def test_explicit_supports_vision_attribute_wins():
    llm = _llm("some-unknown-model")
    llm.supports_vision = True
    supports, _ = _check_vision_support(None, llm)
    assert supports


def test_prepare_keeps_all_image_attachments():
    block, images, tags = _prepare_attachments_and_image(
        attachments=[
            {"kind": "image", "filename": "a.png", "mime_type": "image/png", "image_base64": "AAA"},
            {"kind": "image", "filename": "b.jpg", "mime_type": "image/jpeg", "image_base64": "BBB"},
            {"kind": "document", "filename": "d.txt", "extracted_text": "hola"},
        ],
        image_base64="LEGACY",
        image_mime_type="image/webp",
        context_text="",
    )
    assert images == [("LEGACY", "image/webp"), ("AAA", "image/png"), ("BBB", "image/jpeg")]
    assert tags == ["🖼️ a.png", "🖼️ b.jpg", "📎 d.txt"]
    assert "hola" in block


def test_ensure_vision_falls_back_to_configured_vision_llm(monkeypatch):
    main_llm = _llm("deepseek-chat")
    vision_llm = _llm("google/gemini-2.5-flash")

    async def fake_get_llm_for_user(account_id=None, purpose="main"):
        assert purpose == "vision"
        return vision_llm

    monkeypatch.setattr(orchestrator, "get_llm_for_user", fake_get_llm_for_user)
    llm, supports, label = asyncio.run(_ensure_vision_support("acc-1", main_llm, None))
    assert llm is vision_llm
    assert supports
    assert label == "google/gemini-2.5-flash"


def test_ensure_vision_without_any_vision_model(monkeypatch):
    main_llm = _llm("deepseek-chat")

    async def fake_get_llm_for_user(account_id=None, purpose="main"):
        return _llm("deepseek-chat")  # mismo modelo subyacente: no aporta nada

    monkeypatch.setattr(orchestrator, "get_llm_for_user", fake_get_llm_for_user)
    llm, supports, label = asyncio.run(_ensure_vision_support("acc-1", main_llm, None))
    assert llm is main_llm
    assert not supports
    assert label == "deepseek-chat"
