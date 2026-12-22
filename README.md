# Stremio for Home Assistant (HACS)

Control Stremio on Android TV / Google TV from Home Assistant dashboards, automations, and any Assist voice agent — with real Continue Watching resolution.

## Features

- **`stremio.play` action** (with `return_response` support):
  - **Continue Watching** (omit `title`): picks your most recent unfinished show or movie, advancing finished episodes (`>= 94%`) to the next aired episode via Cinemeta.
  - **Exact & fuzzy matching** across your Stremio library (including dismissed/temp watch history) with Cinemeta fallback for new titles.
  - **Episode navigation**: `season`, `episode`, `episode_offset` (`-1` previous / `+1` next across season boundaries), `mode` (`resume`, `latest`, `first_episode`, `info`).
  - **Disambiguation**: asks when titles collide (e.g. *The Office* 2005 vs 2001, *Dune* 2021 vs 1984) and accepts `year` or `media_type`.
  - **Stream picker option**: set `auto_play: false` to open the stream list instead of `?autoPlay=true`.
  - **TV wake & screensaver dismiss**: wakes your `remote.*` entity if off, or sends `BACK` to dismiss Chromecast Ambient Mode before launching `stremio:///`.
- **`sensor.stremio_continue_watching`**: exposes your current unfinished item as state, plus `summary` and structured `items` (with poster URLs) for dashboards and voice prompts.
- **Built-in Home Assistant Assist LLM tool (`stremio__play`)**: automatically contributed to Home Assistant's Assist API (`llm.py`) — any OpenAI, Google Gemini, Anthropic, or Ollama Assist agent with Device Control enabled gets Stremio voice playback and your Continue Watching context with zero scripts or YAML.
- **UI Config Flow**: sign in once with your Stremio email & password (password is never stored — only the returned `authKey`), paste an existing `authKey`, or leave blank for Cinemeta-only search mode.

## Dashboard card example (no custom cards required)

```yaml
type: markdown
title: Stremio Continue Watching
content: |
  {% for item in state_attr('sensor.stremio_continue_watching', 'items') or [] %}
  {% set ep = (' S%02dE%02d' | format(item.season, item.episode)) if item.type == 'series' and item.season else '' %}
  - **{{ item.name }}**{{ ep }} — {{ 'done' if item.finished else (item.progress_pct ~ '%') }}
  {% endfor %}
```

## Companion voice add-on

Also works seamlessly with [ha-gemini-live-voice](https://github.com/RetRo99/ha-gemini-live-voice) for real-time Gemini Live voice conversations on Home Assistant Voice PE.

## Requirements

- Home Assistant's built-in **Android TV Remote** (`androidtv_remote`) integration configured for your TV (`remote.tv`).
- **Android TV / Google TV** (Chromecast with Google TV, Nvidia Shield, Sony/TCL/Hisense Android TV). `stremio:///` deep links do **not** work on Apple TV, LG webOS, or Samsung Tizen.

## Installation (HACS)

1. In HACS → **Integrations** → menu (`⋮`) → **Custom repositories**, add this repository URL with category **Integration**.
2. Install **Stremio** and restart Home Assistant.
3. Go to **Settings → Devices & Services → Add Integration → Stremio**.

## Example service calls

```yaml
# Continue watching whatever you watched last
action: stremio.play

# Resume a specific show
action: stremio.play
data:
  title: Silicon Valley

# Play previous episode
action: stremio.play
data:
  episode_offset: -1

# Open stream list instead of auto-playing
action: stremio.play
data:
  title: Dune
  year: 2021
  auto_play: false

# Read-only status check (does not touch the TV)
action: stremio.play
data:
  title: The Office
  mode: info
```

## License

MIT
