# animesubinfo2-kodi

Kodi subtitle service for [AnimeSub.info](https://animesub.info), built on
[`animesubinfo2`](../animesubinfo2/). Needs Kodi 21 or newer.

It searches by the name of the playing file and, when that finds nothing, by
what Kodi's library knows about it. Results are ordered by how well they fit the
file; the "sync" badge marks those that name its exact release. A manual search
takes a title, optionally with an episode (`Naruto - 5`); without one, the
playing episode is used.

## Install

From [my Kodi repository](https://github.com/ownadi/repository.ownadi), which also keeps
it up to date. If you have the add-on for the old site (0.2.1 or older), uninstall it
first: it has the same id, and Kodi does not update add-ons installed from a ZIP.

## Layout

- `addon/`: the files Kodi sees (`addon.xml`, entry point, icon, translations).
- `src/animesubinfo2_kodi/`: the code. `service.py` knows nothing about Kodi,
  `addon.py` speaks its plug-in protocol.

`build.py` puts these together with every dependency into an installable ZIP.

## Release

```bash
uv version --package animesubinfo2-kodi --bump minor
git commit -am "Release the Kodi add-on 1.1.0"
git tag animesubinfo2-kodi-v1.1.0
git push origin main animesubinfo2-kodi-v1.1.0
```

The tag runs [the release workflow](../../.github/workflows/release-kodi.yml): it
attaches the ZIP to a GitHub release and has the Kodi repository pick it up. The
add-on bundles the library as it is at the tag, whether or not that is on PyPI.

The secret `KODI_REPOSITORY_TOKEN` lets it do the latter: a fine-grained token with
**Actions: read and write** on `ownadi/repository.ownadi` only. If it has expired, run
that repository's **Publish** workflow by hand.
