# Briefing podcast

Each new script pushed to `scripts/` becomes one MP3, read by Kokoro, and is sent to Telegram.
The setup steps are in SETUP-CLOUD.md, which comes with this folder.

- Speech runs as 3 parallel jobs on GitHub's free runners, then a fourth job joins the parts.
- The voice and speed are the repository variables `PODCAST_VOICE` and `PODCAST_SPEED`.
- The secrets `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` stay in the repository's settings.
- Once the secrets `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` and `YOUTUBE_REFRESH_TOKEN` are set, each episode is also uploaded to YouTube as a video. It's unlisted unless the variable `YOUTUBE_PRIVACY` says otherwise.
- To run the tests: `pip install -r requirements.txt && python -m unittest discover tests`, and `node --test tests/*.test.js`.

## Website

The `site/` folder builds the briefing website, which Vercel publishes on each push. See `site/README.md`.
