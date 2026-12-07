"""Exercise boundary-sized inputs without an application, provider or device."""
import asyncio
import base64
from io import BytesIO
import random
import tracemalloc

import httpx
from fastapi import APIRouter, FastAPI
from PIL import Image
import pytest

from app.chat_attachment import AttachmentInput, MAX_BODY, decode, formats
from app.chat_attachment_routes import LiveMessageRoute


def test_large_synthetic_image_decode_allocation():
    source = BytesIO()
    pixels = random.Random(17).randbytes(512 * 512 * 3)
    Image.frombytes("RGB", (512, 512), pixels).save(source, format="PNG")
    data = source.getvalue()
    turn = AttachmentInput(run_id="fixture", route_revision="a"*64, filename="sample.png",
                           mime_type="image/png", content_b64=base64.b64encode(data).decode())
    tracemalloc.start()
    try:
        meta, images, text = decode(turn, {"formats":formats(True)})
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(images) == 1 and images[0].data == data and not text
    assert meta["size_bytes"] == len(data)
    print(f"synthetic_png_bytes={len(data)} decode_python_peak_bytes={peak}")


@pytest.mark.parametrize(("name", "mime", "encoding"), [
    ("coupon.png", "image/png", "PNG"), ("coupon.jpg", "image/jpeg", "JPEG"),
    ("coupon.webp", "image/webp", "WEBP")
])
def test_single_frame_image_type_and_bytes(name, mime, encoding):
    source = BytesIO()
    Image.new("RGB", (5, 3)).save(source, format=encoding)
    raw = source.getvalue()
    turn = AttachmentInput(run_id="fixture", route_revision="a"*64, filename=name, mime_type=mime,
                           content_b64=base64.b64encode(raw).decode())
    meta, images, _ = decode(turn, {"formats":formats(True)})
    assert meta["mime_type"] == mime and images[0].data == raw
    if encoding != "PNG":
        turn.filename, turn.mime_type = "spoof.png", "image/png"
        with pytest.raises(ValueError, match="Image type"):
            decode(turn, {"formats":formats(True)})


@pytest.mark.asyncio
async def test_stream_limit_and_large_turn_admission():
    app = FastAPI()
    router = APIRouter(route_class=LiveMessageRoute)
    admitted, release = asyncio.Event(), asyncio.Event()

    @router.post("/message")
    async def receive_message(payload: dict):
        if payload.get("wait"):
            admitted.set()
            await release.wait()
        return {"ok": True}

    app.include_router(router)
    async def chunks(value):
        for start in range(0, len(value), 4096):
            yield value[start:start+4096]
    headers = {"content-type":"application/json"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://in-process") as client:
        response = await client.post("/message", content=chunks(b" "*(MAX_BODY+1)), headers=headers)
        assert response.status_code == 413
        content = {"large":"x"*35000}
        first = asyncio.create_task(client.post("/message", json={**content,"wait":True}))
        try:
            await asyncio.wait_for(admitted.wait(), 2)
            assert (await client.post("/message",json=content)).status_code == 409
            assert (await client.post("/message",json={})).status_code == 200
        finally:
            release.set()
            assert (await first).status_code == 200
        assert (await client.post("/message",json=content)).status_code == 200
