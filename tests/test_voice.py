"""Gnani adapter tests use synthetic WAV data and never consume provider credits."""
import io
import wave
import pytest
import httpx
from sqlalchemy import text
from twiggy import db, voice
from twiggy.auth import Profile,create_identity
from twiggy.app import app

def wav(seconds=1,rate=16000,channels=1):
    data=io.BytesIO()
    with wave.open(data,"wb") as f:
        f.setnchannels(channels);f.setsampwidth(2);f.setframerate(rate)
        f.writeframes(b"\0\0"*rate*channels*seconds)
    return data.getvalue()

@pytest.fixture
def identity(tmp_path,monkeypatch):
    monkeypatch.setattr(db,"engine",db.make_engine("sqlite:///"+str(tmp_path/"voice.db")))
    monkeypatch.setenv("GNANI_API_KEY","synthetic-not-a-real-key")
    monkeypatch.setenv("GNANI_ENABLE","1")
    db.initialize()
    return create_identity(Profile(diet="veg",allergens=[],city="Bengaluru",budget=500))

def test_wav_validation():
    assert voice.duration(wav())==1
    for invalid in (b"",b"not audio",wav(16),wav(rate=8000),wav(channels=2),wav()[:-3]):
        with pytest.raises(ValueError):
            voice.duration(invalid)

def test_persistent_credit_cap(identity):
    for _ in range(12):
        assert voice.reserve(15)
    assert not voice.reserve(1)
    with db.session() as session:
        assert session.execute(text("SELECT calls,seconds FROM voice_quota")).one()==(12,180)

@pytest.mark.asyncio
async def test_authenticated_transcription_is_opt_in_and_non_mutating(identity,monkeypatch):
    calls=[]
    async def fake(audio,language):
        calls.append((voice.duration(audio),language))
        return "मुझे पनीर चाहिए"
    monkeypatch.setattr(voice,"transcribe",fake)
    headers={"Authorization":"Bearer "+identity,"Content-Type":"audio/wav"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
        assert (await client.post("/api/voice/transcribe",content=wav(),headers={"Content-Type":"audio/wav"})).status_code==401
        monkeypatch.setenv("GNANI_ENABLE","0")
        assert (await client.post("/api/voice/transcribe",content=wav(),headers=headers)).status_code==503
        monkeypatch.setenv("GNANI_ENABLE","1")
        assert (await client.get("/api/voice/status",headers=headers)).json()=={"gnani_enabled":True}
        assert (await client.post("/api/voice/transcribe",content=b"wrong",headers=headers)).status_code==422
        assert (await client.post("/api/voice/transcribe?language=invalid",content=wav(),headers=headers)).status_code==422
        response=await client.post("/api/voice/transcribe?language=indic-auto",content=wav(),headers=headers)
        assert response.status_code==200 and response.json()=={"transcript":"मुझे पनीर चाहिए"}
        assert calls==[(1,"indic-auto")]
        assert (await client.get("/api/cart",headers=headers)).json()["items"]==[]
    with db.session() as session:
        assert session.execute(text("SELECT calls,seconds FROM voice_quota")).one()==(1,1)

@pytest.mark.asyncio
async def test_provider_contract_uses_only_server_key_and_audio(identity,monkeypatch):
    class Client:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def post(self,url,**kwargs):
            assert url==voice.URL
            assert kwargs["headers"]=={"X-API-Key-ID":"synthetic-not-a-real-key"}
            assert kwargs["data"]=={"model":"prisma-v3.0","language_code":"indic-auto"}
            assert kwargs["files"]["audio_file"][2]=="audio/wav"
            return httpx.Response(200,json={"success":True,"transcript":"   paneer under 300   "},request=httpx.Request("POST",url))
    monkeypatch.setattr(voice.httpx,"AsyncClient",lambda **kw:Client())
    assert await voice.transcribe(wav(),"indic-auto")=="paneer under 300"
