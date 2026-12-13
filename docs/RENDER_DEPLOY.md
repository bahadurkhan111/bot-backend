# Deploying the backend on Render

The backend runs on Render as a Docker web service (it uses the `Dockerfile`).

## Why prediction history kept going back to March

Render wipes the container's disk on every deploy and restart. The old
pattern tracker wrote to `data/predictions/*.json` and the app used a SQLite
file, both inside the container, so every deploy went back to the copy in
the repository (last entries: March 2026). Predictions, outcomes, wins and
blowouts now live in the database, so they only last on Render when
`DATABASE_URL` points at a real database.

## One-time setup

1. In Render, create a **PostgreSQL** database (any paid plan; the free one
   is deleted after a while). Check the current price on Render before
   creating it.
2. Open the backend web service, then **Environment**, and set:

   | Key | Value |
   |-----|-------|
   | `DATABASE_URL` | the database's **Internal Database URL** |
   | `DEBUG` | `False` |
   | `SECRET_KEY` | a long random string |
   | `ALLOWED_HOSTS` | `.onrender.com` (plus any custom domain) |
   | `CORS_ALLOWED_ORIGINS` | the frontend's address, e.g. `https://your-frontend.onrender.com` |
   | `GROQ_API_KEY` / `GEMINI_API_KEY` | as before |

   `RENDER_EXTERNAL_HOSTNAME` is set by Render and is added to the allowed
   hosts automatically. `CORS_ALLOWED_ORIGIN_REGEXES` can be used instead of
   `CORS_ALLOWED_ORIGINS` for preview URLs.
3. Set the service's **Health Check Path** to `/api/health/`.
4. Deploy. On start the container runs `migrate`, copies the old JSON log
   into the database once, and starts gunicorn on Render's `$PORT`.

## Outcomes (wins, blowouts, accuracy)

Final scores are pulled from ESPN automatically, at most every 30 minutes,
whenever `/api/patterns/`, `/api/accuracy/`, `/api/predict/` or the chatbot
is used. To run it on a schedule as well, add a Render **Cron Job** with the
same image and the command:

    python manage.py sync_outcomes

or call `POST /api/outcomes/sync/`.

A prediction can only be matched to a game when it has both team names and
a game date, which `/api/predict/` and the chatbot now save.
