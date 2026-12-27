"""Optional, credit-bounded Gnani REST transcription; no cart side effects."""
import io
import math
import os
import wave
import httpx
from sqlalchemy import text
from twiggy import db

URL="https://api.vachana.ai/stt/v3"
MAX_SECONDS=15
MAX_BYTES=MAX_SECONDS*16000*2+128
LANGUAGES={"indic-auto","hi-IN","en-IN"}

def enabled():
    return bool(os.getenv("GNANI_API_KEY","").strip()) and os.getenv("GNANI_ENABLE","")=="1"

def duration(audio:bytes)->int:
    if not audio or len(audio)>MAX_BYTES:
        raise ValueError("Audio is too large or empty")
    try:
        with wave.open(io.BytesIO(audio),"rb") as wav:
            frames=wav.getnframes()
            if (wav.getnchannels()!=1 or wav.getsampwidth()!=2 or wav.getframerate()!=16000
                    or wav.getcomptype()!="NONE" or not 0<frames<=MAX_SECONDS*16000
                    or len(wav.readframes(frames))!=frames*2):
                raise ValueError("Expected up to 15 seconds of mono 16 kHz PCM WAV audio")
            return math.ceil(frames/16000)
    except (wave.Error,EOFError):
        raise ValueError("Invalid WAV recording") from None

def reserve(seconds):
    # Lifetime caps, not reset by process restart; failed requests count too.
    # An atomic conditional update protects shared demo-account usage.
    with db.session(write=True) as session:
        session.execute(text("INSERT INTO voice_quota (id,calls,seconds) VALUES (1,0,0) ON CONFLICT (id) DO NOTHING"))
        result=session.execute(text("UPDATE voice_quota SET calls=calls+1, seconds=seconds+:seconds "
                                    "WHERE id=1 AND calls<20 AND seconds+:seconds<=180"),{"seconds":seconds})
        return result.rowcount==1

async def transcribe(audio,language):
    if language not in LANGUAGES:
        raise ValueError("Unsupported language")
    # No implicit retries: every upstream attempt may consume credits.
    key=os.getenv("GNANI_API_KEY","").strip()
    async with httpx.AsyncClient(timeout=20) as client:
        response=await client.post(URL,headers={"X-API-Key-ID":key},
            files={"audio_file":("recording.wav",audio,"audio/wav")},
            data={"model":"prisma-v3.0","language_code":language})
        response.raise_for_status()
        body=response.json()
        transcript=body.get("transcript")
        if body.get("success") is not True or not isinstance(transcript,str):
            raise ValueError("Invalid transcription response")
        return transcript.strip()[:2000]
