"""
Vide Music Streaming Backend
FastAPI + yt-dlp for real-time YouTube audio streaming
"""

import asyncio
import time
from typing import Optional
from concurrent.futures import ThreadPoolExecutor

import yt_dlp
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="Vide Music API", version="1.0.0")

# CORS for Flutter
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

executor = ThreadPoolExecutor(max_workers=8)

# Simple in-memory cache for stream URLs (they expire quickly)
_stream_cache: dict[str, dict] = {}
CACHE_TTL = 300  # 5 minutes


def _format_duration(seconds: Optional[int | float]) -> str:
    """Format seconds to mm:ss or hh:mm:ss."""
    if not seconds:
        return "0:00"
    
    seconds = int(seconds)
    h, remainder = divmod(seconds, 3600)
    m, s = divmod(remainder, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def get_ydl_options():
    return {
        "format": "bestaudio/best",
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "nocheckcertificate": True,
        "skip_download": True,
        # Better bypass for cloud IP blocking
        "extractor_args": {"youtube": {"player_client": ["android", "web"]}},
    }


def _run_ytdlp_search(query: str, limit: int = 15) -> list[dict]:
    """Search YouTube using yt-dlp as a library."""
    ydl_opts = {
        **get_ydl_options(),
        "extract_flat": True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
            if not info:
                return []

            entries = info.get("entries", [])
            results = []
            for data in entries:
                if not data:
                    continue
                video_id = data.get("id", "")
                dur = data.get("duration")
                results.append({
                    "id": video_id,
                    "title": data.get("title", "Unknown"),
                    "channel": data.get("channel", data.get("uploader", "Unknown")),
                    "duration": _format_duration(dur),
                    "duration_seconds": int(dur) if dur else 0,
                    "thumbnail": data.get("thumbnail", "")
                    or f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
                    "view_count": int(data.get("view_count") or 0),
                    "url": f"https://www.youtube.com/watch?v={video_id}",
                })
            return results
    except Exception as e:
        print(f"Search error: {e}")
        return []


def _get_stream_url(video_id: str) -> dict:
    """Extract the best audio stream URL using yt-dlp."""
    # Check cache
    cached = _stream_cache.get(video_id)
    if cached and time.time() - cached["timestamp"] < CACHE_TTL:
        return cached["data"]

    url = f"https://www.youtube.com/watch?v={video_id}"
    ydl_opts = {
        **get_ydl_options(),
        "format": "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best",
        "extract_flat": False,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            data = ydl.extract_info(url, download=False)
            if not data:
                raise Exception("No data returned")

            # Get stream URL
            stream_url = data.get("url", "")

            # If no direct URL, check formats for audio-only
            if not stream_url:
                formats = data.get("formats", [])
                audio_formats = [
                    f for f in formats
                    if f.get("acodec", "none") != "none"
                    and f.get("vcodec") in ("none", None)
                ]
                if audio_formats:
                    audio_formats.sort(
                        key=lambda x: x.get("abr", 0) or x.get("tbr", 0) or 0,
                        reverse=True,
                    )
                    stream_url = audio_formats[0].get("url", "")
                elif formats:
                    stream_url = formats[-1].get("url", "")

            dur = data.get("duration")
            response_data = {
                "id": video_id,
                "title": data.get("title", "Unknown"),
                "channel": data.get("channel", data.get("uploader", "Unknown")),
                "duration": _format_duration(dur),
                "duration_seconds": int(dur) if dur else 0,
                "thumbnail": data.get("thumbnail", "")
                or f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
                "stream_url": stream_url,
                "view_count": int(data.get("view_count") or 0),
            }

            # Cache it
            _stream_cache[video_id] = {
                "data": response_data,
                "timestamp": time.time(),
            }

            return response_data

    except Exception as e:
        print(f"Stream error: {e}")
        raise Exception(f"Failed to extract stream: {e}")


@app.get("/")
async def root():
    return {"status": "ok", "service": "Vide Music API", "version": "1.0.0"}


@app.get("/search")
async def search(q: str = Query(..., min_length=1, description="Search query")):
    """Search YouTube for music."""
    loop = asyncio.get_event_loop()
    try:
        results = await loop.run_in_executor(executor, _run_ytdlp_search, q)
        return {"query": q, "results": results, "count": len(results)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/stream")
async def stream(id: str = Query(..., min_length=1, description="YouTube video ID")):
    """Get audio stream URL for a YouTube video."""
    loop = asyncio.get_event_loop()
    try:
        data = await loop.run_in_executor(executor, _get_stream_url, id)
        if not data.get("stream_url"):
            raise HTTPException(status_code=404, detail="No audio stream found")
        return data
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy", "timestamp": time.time()}


if __name__ == "__main__":
    import uvicorn
    import os
    
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
