# Munchy Server Project

## Codex Cloud mode

Connect this repository on main to a private Codex Cloud environment. Run `bash cloud/setup.sh` from the repository root during setup, then publish it. For each edition provide the five PDFs privately in a task with file access and ask Codex to make Munchy for that date. [AGENTS.md](AGENTS.md) describes this workflow. No Telegram credentials or separate AI API are needed for this mode. Keep input PDFs outside Git. The remaining instructions cover the separate Telegram deployment.

## Telegram mode

A private Telegram inbox for the Delhi edition of Munchy News. Send five original newspaper PDFs to your dedicated bot. The worker uses a vision model to choose original clippings, generates one indexed PDF and replies in the same private chat. GitHub hosts the code and tests. An always-on machine runs the bot.

## Daily use

1. Send /date 2026-12-17 with the actual edition date. This selection persists. Use /date today to follow the Telegram message date in India.
2. Upload documents one at a time or as a file album. Give each file its own short caption below when filenames are ambiguous. Wait for acknowledgement before switching dates.
3. The fifth distinct paper starts processing. Send /status for missing papers or job state. Use /pdf to resend a finished edition without rebuilding. Use /retry for a failed build after addressing the cause. A wrong upload can be replaced under its code while waiting or failed. Completed editions are locked.

| Caption | Delhi source |
| --- | --- |
| TH | The Hindu |
| HT | Hindustan Times |
| IE | The Indian Express |
| TOI | The Times of India |
| DB | Dainik Bhaskar |

## One-time server setup

Use Linux with Docker Engine and Compose v2, storage for large PDFs and a compatible vision endpoint. One worker per bot. No public webhook, port forwarding or GitHub secrets required.

1. Create a dedicated bot with [BotFather](https://t.me/BotFather). Keep its token private. Get your own numeric Telegram user ID, for example from the sender ID in your own bot's private test message via [getUpdates](https://core.telegram.org/bots/api#getupdates) before starting the worker. The owner ID is not the bot ID.
2. Obtain an application API ID and hash at [my.telegram.org](https://my.telegram.org/apps). These are separate from the bot token. The stack uses the [local Bot API](https://core.telegram.org/bots/api#using-a-local-bot-api-server) for large PDFs and shares its file directory read-only with the worker. See [container options](https://github.com/aiogram/telegram-bot-api).
3. Configure an OpenAI-compatible chat completions endpoint with image input, JSON object output, Hindi/English reading, long context and enough output for about 110 selection IDs. Supply the actual installed model name in VISION_MODEL. A [local Ollama endpoint](https://docs.ollama.com/api/openai-compatibility) is an option. Start the model service separately. It must be reachable from the worker network. Restrict access to the server itself and its Docker network. For remote providers use HTTPS and a provider key in VISION_KEY. Only use a provider authorized to receive page images, captions and editorial data. API charges can apply. No browser session, ChatGPT login or API credits are included.
4. On the server run the following. Use a private terminal. Keep credentials out of Git, chat, screenshots and CI logs.

~~~sh
git clone https://github.com/Anoop4525/newspaper.git
cd newspaper
umask 077
cp .env.example .env
nano .env
docker compose config --quiet
docker compose build worker
~~~

5. Before moving a bot from Telegram's cloud API follow [Telegram's migration instructions](https://github.com/tdlib/telegram-bot-api#moving-a-bot-to-a-local-server). Stop any previous poller first. For a cloud bot, the optional one-time helper below asks for the token privately and removes the webhook and logs out only after you type the bot username. Do not use it on an unrelated active bot. Do not repeat this migration on normal restarts.

~~~sh
docker compose run --rm --no-deps -v "$PWD/telegram_setup.py:/app/telegram_setup.py:ro" worker python telegram_setup.py
~~~

6. Start the stack. Send /start to your private bot and check /status before uploading real files.

~~~sh
docker compose up -d
docker compose ps
docker compose logs --tail 30 worker
~~~

To update, pull a reviewed revision and run docker compose up -d --build. Stop with docker compose stop. The stack uses the community aiogram image. Pin an inspected digest for a long-running deployment. Never publish port 8081. The worker needs read access to the shared Telegram file paths and write access to /data. If access fails, check volume ownership and group permissions on your server.

## Processing and limits

- Each source is capped at 80 pages and MAX_FILE_MB, initially 150 MB. A job is keyed by date and the five input hashes. Source files and cached model responses stay in the persistent volumes. Plan disk space and a retention policy for both volumes. Telegram chat copies are separate. Only process material you have the right to use.
- The worker checks printed issue dates and regional edition signals with the model. It asks for complete stories, event deduplication, continuation matching, HT Number Theory and the original Munchy section order. It reviews crop sheets and page thumbnails. The renderer validates bounds, overlaps, 30–60 pages, internal index, bookmarks, return links, two Sports pages maximum and one Entertainment page maximum. No article links or social section. See [editorial checklist](docs/Rules.md).
- This is automated curation. Model-generated boxes, date detection, story matching, ads, HT recognition and factual interpretation can be wrong. There is no independent fact-check service. Check the PDF before forwarding it. If a review fails the worker pauses instead of delivering a PDF.
- Calls are cached by model, endpoint, prompt and image within each input version. The default ceiling is 260 uncached requests per input version, including failed requests. A typical job needs one per source page, a selection call and review sheets. This is not a token or spending guarantee. Configure provider spending limits separately. Changing a source creates a new version. Processing time depends on the model and machine.
- Processing resumes after a restart. Delivery can be repeated if interrupted after upload. Use /pdf if a ready file was not delivered. Never run two instances against the same token or volume.

## Diagnostics

The worker stores jobs under /data/YYYY-MM-DD. Check job.json, active.json and the active runs/VERSION/YYYY-MM-DD folder. The latter contains cache, input, work and error.log on a stage error. The work directory contains candidates.json, selection.json, clips.txt, review.json, inventory.json, checkpoint.json, check sheets and flag.txt when a sheet fails. These files can contain private newspaper content. Keep them off GitHub.

For failed crop review inspect the affected source page and candidate ID. Put corrections.json beside that run's work folder with verified page percentages measured from top left. Use only IDs from the current candidates.json. Example with a corrected rectangle and one excluded main ID follows.

~~~json
{"boxes":{"12":[5.2,10,66.4,79.2]},"exclude":["53"]}
~~~

Send /retry. Number Theory cannot be excluded. If a file was wrong, upload its replacement instead. A repeated date mismatch, model schema failure or coverage gap requires investigation. Cached good responses are reused. For a persistent incorrect model result correct the inputs or change the model configuration. If the API call budget is reached, review the cost before changing MAX_EDITION_CALLS. A malformed or inaccessible provider, locked PDF, wrong local Bot API path or conflicting Telegram poller can also block processing.

## Test without credentials

Use Python 3.12 in a virtual environment.

~~~sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python selftest.py
~~~

The integration test generates five temporary PDFs, simulates Telegram and the model, runs the real crop, layout and export pipeline, then checks the returned document. The additional self-test covers a continuation, an orphan jump and duplicate rejection. Neither test connects to a real provider. GitHub Actions runs the test suite, Compose configuration check and image build on pushes and pull requests. It does not deploy a server.
