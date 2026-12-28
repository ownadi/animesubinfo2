# animesubinfo2

Async Python client for finding and downloading anime subtitles from
[AnimeSub.info](https://animesub.info). Written for version 2.0 of the site,
launched in December 2026.

## Install

```bash
pip install animesubinfo2
```

Python 3.11 or newer; tested up to 3.15.

## Quick start

Find the best subtitles for a video file by its name, and save them:

```python
import asyncio
from animesubinfo2 import AnimeSubInfo

VIDEO = "[SubsPlease] Platinum End - 01 [1080p].mkv"

async def main():
    async with AnimeSubInfo() as client:
        best = await client.find_best(VIDEO)
        if best is None:
            return
        print(best.subtitle.id, best.subtitle.author, best.score)

        file = await client.download_best_file(best, VIDEO)
        with open(file.filename, "wb") as target:
            target.write(file.content)

asyncio.run(main())
```

`find_matches(VIDEO)` returns every candidate, best first.

## Browsing

```python
async for anime in client.search("naruto"):
    print(anime.slug, anime.title, anime.subtitle_count)

async for entry in client.iter_subtitles("naruto-tv", episode=5):
    print(entry.id, entry.author, entry.date)

subtitle = await client.get_subtitle("naruto-tv/odc-5-kuna-kun")
print(subtitle.description, subtitle.files)
```

## Options

```python
from animesubinfo2 import AnimeSubInfo, ClientConfig, RateLimit
from animesubinfo2.cache import SqliteCache    # pip install "animesubinfo2[cache]"

# Keep the cache between runs (the default cache lives in memory).
async with SqliteCache("~/.cache/animesubinfo2.db") as cache:
    async with AnimeSubInfo(cache=cache) as client:
        ...

AnimeSubInfo(cache=None)                       # no cache
AnimeSubInfo(filename_parser="anitopy")        # pip install "animesubinfo2[anitopy]"
AnimeSubInfo(ClientConfig(user_agent="my-app/1.0", rate_limit=RateLimit(2, per=1.0)))
```

## Development

```bash
uv sync --all-packages --all-extras
uv run pytest                 # offline suite
uv run pytest -m live         # against the real site
uv run basedpyright
```
