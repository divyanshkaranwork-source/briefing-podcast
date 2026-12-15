# Briefing podcast

Each new script pushed to `scripts/` becomes one MP3, read by Kokoro, and is sent to Telegram.
The setup steps are in SETUP-CLOUD.md, which comes with this folder.

- Speech runs as 3 parallel jobs on GitHub's free runners, then a fourth job joins the parts.
- The voice and speed are the repository variables `PODCAST_VOICE` and `PODCAST_SPEED`.
- The secrets `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` stay in the repository's settings.
- To also upload the whole episode to YouTube as one long video, set the variable `YOUTUBE_FULL_EPISODE` to `true`.

## YouTube Shorts

Each new shorts file pushed to `shorts/` becomes 10 to 15 vertical videos, one per story, made by `podcast/shorts.py` and uploaded to YouTube by `.github/workflows/shorts.yml`.

- Each short has the story's headline, up to 3 key points, captions that follow the voice word by word, and a quiet music bed made in code, so there are no music rights to clear.
- With a free Pexels key in the secret `PEXELS_API_KEY`, each short gets a matching stock photo behind it. Without one, it uses a coloured background for the story's area.
- Uploads need the secrets `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` and `YOUTUBE_REFRESH_TOKEN`. Shorts are unlisted unless the variable `YOUTUBE_PRIVACY` says `public` or `private`.
- Optional variables: `SHORTS_SPACING_MINUTES` releases public shorts that many minutes apart; `SHORTS_VOICE`, `SHORTS_SPEED`, `SHORTS_BRAND` (the name at the top) and `SHORTS_MUSIC` (`off` for none).
- The links go to Telegram when the uploads finish.
- The fonts in `assets/fonts` are Anton and Montserrat, under the SIL Open Font License.
- To try one on your computer: `python podcast/shorts.py sample --file "shorts/Shorts, 2026-12-16.txt" --only 1`.

## Tests

`pip install -r requirements.txt && python -m unittest discover tests`, and `node --test tests/*.test.js`.

## Website

The `site/` folder builds the briefing website, which Vercel publishes on each push. See `site/README.md`.
