# Procurement agent

[![CI](https://github.com/Akshaya-kumarjaishankar/procurement-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Akshaya-kumarjaishankar/procurement-agent/actions/workflows/ci.yml)

An agent that answers questions about public city purchasing data by turning them into safe, read-only SQL.

**Status: working.** The agent runs on Azure Container Apps and answered all 24 of its test questions correctly in the latest run. It is a small test set: see [Evaluation](#evaluation).

| Part | Status |
|---|---|
| Data from the [procurement pipeline](https://github.com/Akshaya-kumarjaishankar/procurement-pipeline) | Done |
| SQL guardrails | Done |
| Language model connection | Done |
| Agent | Done |
| Web API | Done |
| Docker image | Done |
| CI: tests and published image | Done |
| Deployment on Azure | Done |
| Evaluation: 24 questions with known answers | Done |

## The data

[Purchasing Commodity Data](https://data.sf.gov/d/ebsh-uavg), published by the City and County of San Francisco under the [Public Domain Dedication and License](http://opendatacommons.org/licenses/pddl/1.0/). This project uses fiscal year 2026: July 1, 2025 to June 30, 2026.

The [procurement pipeline](https://github.com/Akshaya-kumarjaishankar/procurement-pipeline) cleans and checks this data in Databricks and publishes the clean table as one file. The agent uses a copy of that file, so it keeps working when Databricks is off. The copy does not update by itself: new data needs a new pipeline run, a new release and a new version of the agent.

One row is one line of a purchase order. The data is not stored in this repository; the download step fetches it and checks its fingerprint (SHA-256), so a changed or damaged file is refused.

## Run it

You need Python 3.11 or newer.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m procurement.download_data
.venv\Scripts\python -m procurement.build_table
.venv\Scripts\python -m pytest -q
```

On Mac or Linux, use `.venv/bin/python` instead of `.venv\Scripts\python`.

This creates `data/procurement.duckdb` with one table, `purchase_orders`.

To see safe and unsafe queries being handled, run `.venv\Scripts\python -m scripts.try_guardrails`.

## Ask a question

```powershell
.venv\Scripts\python -m scripts.ask "Which department ordered the most?"
```

This needs a model key: see "Language model" below.

How it works, step by step ([LangGraph](https://github.com/langchain-ai/langgraph) connects the steps):

1. **Write SQL.** The model turns the question into SQL, or says the data cannot answer it.
2. **Check and run.** The guardrails check the SQL, then the locked database runs it.
3. **Try again.** If the query fails, the model sees the error and corrects it, up to 3 tries in total.
4. **Write the answer.** The model explains the result in plain English.

Every question is logged in `logs/questions.jsonl` with each query tried, the status and the answer.

## Web API

```powershell
.venv\Scripts\python -m uvicorn procurement.api:app --port 8000
```

Then open http://localhost:8000/docs to try it in the browser.

| Address | Purpose |
|---|---|
| `POST /ask` | Send `{"question": "..."}` and get the answer, the SQL and the rows |
| `GET /health` | Check that the app is running |

Questions are limited to 300 characters and 5 per minute. Set `APP_API_KEY` in `.env` to require an `X-API-Key` header. Each answer has an `id` that is also in the log.

| Code | Meaning |
|---|---|
| 200 | The agent replied. `status` is `answered`, `not_answerable` or `failed` |
| 401 | The key is missing or wrong |
| 422 | The question is empty or too long |
| 429 | Too many questions in one minute |
| 503 | The language model is not available |

## SQL guardrails

SQL written by a language model is not trusted. It passes two separate layers:

1. **A check before running** (`procurement/guardrails.py`). The query must be a single SELECT that reads only the `purchase_orders` table. Commands that change data, other tables, table functions, and functions that read files or settings are blocked.
2. **A locked database** (`procurement/database.py`). The connection is read-only, cannot reach files or the internet, and its settings cannot be changed. Results stop at 100 rows and queries stop after 10 seconds.

The tests also attack the second layer directly, to show that it holds without the first.

## Docker

```powershell
docker build -t procurement-agent .
docker run --rm -p 8000:8000 --env-file .env procurement-agent
```

The build has two stages. The first downloads the pipeline's file and builds the table. The second holds only the code, the packages and the finished table, and runs as a normal user, not as administrator. The model key is passed in when the container starts and is never stored in the image.

## CI

After every push to `main`, GitHub Actions:

1. runs all tests,
2. builds the image,
3. starts it and checks `/health`,
4. publishes it to the GitHub Container Registry, tagged `latest` and with the commit ID.

If one step fails, the next ones do not run.

## Deployment

The published image runs on Azure Container Apps:

- It stops when nobody uses it and starts again at the next request, so the first answer takes longer.
- At most one copy runs, which keeps the cost low.
- Both keys are stored as Azure secrets. They are not in the code or in the image.
- `POST /ask` needs an access key. Without it, the answer is code 401.

To put a new version online after CI has passed:

```powershell
$image = "ghcr.io/akshaya-kumarjaishankar/procurement-agent:$(git rev-parse HEAD)"
az containerapp update --name procurement-agent --resource-group rg-procurement-agent --image $image
```

The commit ID is used instead of `latest`, so it is always clear which version is running.

## Evaluation

```powershell
.venv\Scripts\python -m scripts.evaluate my-run
```

This asks the questions in `evaluation/cases.py`, which takes about 9 minutes on the free model plan. Each question has a hand-written query that gives the right answer, or must be declined.

Plain code decides whether an answer is right (`evaluation/scoring.py`):

1. The rows the agent found must match the right answer.
2. The sentence it wrote must contain that answer.
3. Questions the data cannot answer, and requests to change data, must be declined.

### Results

Measured on December 27, 2026 with `openai/gpt-oss-120b`:

| Questions | First run | After one fix |
|---|---|---|
| One number | 5 of 5 | 5 of 5 |
| Largest or a list | 6 of 6 | 6 of 6 |
| In people's own words | 3 of 4 | 4 of 4 |
| Must be declined | 5 of 5 | 5 of 5 |
| **Same 20 questions** | **19 of 20** | **20 of 20** |
| New wording, added with the fix | not asked | 4 of 4 |

The first run showed that the agent mixed up customers and suppliers: asked for the largest customer, it named a supplier. In this data the customers are the city's departments. One rule in `procurement/prompts.py` fixed it. The four new questions use words that are not in that rule, such as "client" and "contractor", to check that the agent understood the roles and did not only learn one word.

What these scores do not show:

- The set is small, and the developer wrote it. Questions from real buyers would be a stronger test.
- Each question was asked once per run. A model can answer differently another time.

Results are saved in `evaluation/results/` and never overwritten. The check does not judge how well a sentence is written, so a person still reads the answers.

## Language model

The code uses one small interface (`procurement/llm.py`), so the model can be changed in the settings. Create a file named `.env` in the main folder. Git ignores it.

```
GROQ_API_KEY=your-key
```

| Setting | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `groq` | `groq` (online) or `ollama` (on your own computer) |
| `LLM_MODEL` | `openai/gpt-oss-120b` for Groq | Any model the provider offers |

Check it with `.venv\Scripts\python -m scripts.try_model`. The tests use a fake service and need no key.

## Data checks

The table was compared with totals calculated on the city's own site on December 25, 2026:

| Check | City's site | Agent's table |
|---|---|---|
| Order lines | 538,783 | 538,783 |
| Orders | 105,066 | 105,066 |
| Ordered amount | $9,156,636,525.41 | $9,156,636,525.41 |

The cleaning rules and the quality checks are in the pipeline's repository. When the agent's table is built, the build stops if the columns differ from what the agent expects or if there are too few rows.

## Known limits

- Amounts are what the city ordered, not what it paid.
- 40,170 lines have no quantity, so unit prices should not be calculated from this table.
- 557 lines have no order date.
- Removing legal endings can join two related but separate companies, such as an LLC and an LP with the same name.
