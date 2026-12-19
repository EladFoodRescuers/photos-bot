"""Checks the exact HTTP requests the bot builds (fake network, nothing is sent)."""
import asyncio, io, json, os
os.environ.update({"ANTHROPIC_API_KEY": "k", "GOOGLE_CLIENT_ID": "c", "GOOGLE_CLIENT_SECRET": "s",
                   "GOOGLE_REFRESH_TOKEN": "r", "WA_TOKEN": "w", "WA_PHONE_NUMBER_ID": "123"})
import httpx
from brain import Brain, thumbnail
from google_api import Google
from whatsapp import WhatsApp

seen = []
def handler(req: httpx.Request):
    seen.append(req)
    u = str(req.url)
    if "api.anthropic.com" in u:
        body = json.loads(req.content)
        assert body["model"] and body["messages"][0]["content"][2]["type"] == "image"
        return httpx.Response(200, json={"content": [{"type": "text", "text": 'Here: {"domain":"kitchen","event":"סדנה","images":[{"n":1,"minors_suspected":true,"quality":4},{"n":2,"minors_suspected":false,"quality":5,"human":5}],"highlights":[1,2],"summary":"s"}'}]})
    if "oauth2.googleapis.com/token" in u:
        return httpx.Response(200, json={"access_token": "AT", "expires_in": 3600})
    if "mediaItems:batchCreate" in u:
        assert req.headers["authorization"] == "Bearer AT"
        return httpx.Response(200, json={"newMediaItemResults": [{"mediaItem": {"id": "M1"}}]})
    if "/v1/uploads" in u:
        assert req.headers["x-goog-upload-protocol"] == "raw"
        return httpx.Response(200, text="UPTOKEN")
    if "/values/" in u:
        return httpx.Response(200, json={})
    if "graph.facebook.com" in u and req.method == "POST":
        b = json.loads(req.content); assert b["messaging_product"] == "whatsapp"
        if b.get("type") == "interactive":
            assert len(b["interactive"]["action"].get("buttons", [])) <= 3
        return httpx.Response(200, json={"messages": [{"id": "x"}]})
    return httpx.Response(404)

async def main():
    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    from PIL import Image
    buf = io.BytesIO(); Image.new("RGB", (4000, 3000)).save(buf, "JPEG"); t = thumbnail(buf.getvalue())
    assert t and Image.open(io.BytesIO(t)).size == (768, 576)
    r = await Brain(c).analyze(caption="", sender_name="d", day="2026-12-19", events=[], images=[(1, t), (2, t)], file_count=2)
    assert r["domain"] == "kitchen" and r["highlights"] == [2], r     # flagged photo 1 dropped
    g = Google(c)
    tok = await g.photos_upload(b"x", "a.jpg", "image/jpeg"); assert tok == "UPTOKEN"
    assert await g.photos_create("ALB", [(tok, "d")]) == ["M1"]
    await g.sheet_update("S", "'מקבצים'!A2:Q2", [[1]])
    assert "%D7%9E%D7%A7%D7%91%D7%A6%D7%99%D7%9D" in str(seen[-1].url)
    wa = WhatsApp(c)
    await wa.buttons("972", "q", [("a", "1"), ("b", "2"), ("c", "3")])
    await wa.menu("972", "q", "בחר", [(f"d:{i}", "x" * 30, "") for i in range(9)])
    await wa.text("972", "hi")
    print("✓ http: Claude request + JSON parsing, Google token/upload/create/sheet URLs, WhatsApp payloads")
asyncio.run(main())
