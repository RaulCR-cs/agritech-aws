# Agritech on AWS (Free Tier)

[![tests](https://github.com/RaulCR-cs/agritech-aws/actions/workflows/tests.yml/badge.svg)](https://github.com/RaulCR-cs/agritech-aws/actions/workflows/tests.yml)

![Banner](assets/banner.png)

Side note: I made the banner above in Blender, from this project's own numbers. No AI images.

A small working slice of the Millennium Agritech design. Fake farm sensors send readings to an API, a Lambda checks each one and stores it, and a dashboard plots them.

![Dashboard](assets/dashboard.png)

## Phase 1: local, free
```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python sensor_sim.py --readings 200
.venv\Scripts\streamlit run dashboard.py
```

## Phase 2 dry run: local, still free
Runs the real Lambda code behind a local stand-in for API Gateway, with SQLite in place of DynamoDB.
```
.venv\Scripts\python tests/test_lambda.py
.venv\Scripts\python local_api.py
.venv\Scripts\python sensor_sim.py --readings 100 --endpoint http://127.0.0.1:8600/readings
```
Use 127.0.0.1, not localhost. On Windows, localhost tries IPv6 first and adds about 2 s to every request (measured 2.11 s vs 0.015 s).

Result on 2026-12-11: 300 readings sent, 300 stored, 7.7 s total. Four bad requests (missing fields, humidity 150, null timestamp, broken JSON) all came back as 400 and nothing was stored.

## What happens at the 5 a second cap
The deployed API allows 5 requests a second with a burst of 10, and the simulator sends as fast as it can. So I rebuilt the cap locally (`throttle.py`, a token bucket that reads its numbers from `template.yaml`) and sent the same 300 readings four ways (`throttle_experiment.py`, results in `results/throttle.json`):

| How it sends | Stored | Lost | Requests | Time |
|---|---|---|---|---|
| As fast as possible, no retries | 18 | 282 | 300 | 1.7 s |
| Retry a 429 with a random, growing wait | 300 | 0 | 649 | 58.0 s |
| Paced at 5 a second | 300 | 0 | 300 | 59.8 s |
| Paced at 4.5 a second | 300 | 0 | 300 | 66.5 s |

Without retries, 94% of the readings were refused. Retries saved all of them but took twice the requests. Pacing at the cap got everything through with no wasted requests and took about as long, so the simulator now has a `--rate` option, and it still retries 429s, server errors and dropped connections (never a 400, since that reading is bad). `python local_api.py --throttle` turns the cap on for the dry run.

## Phase 2: AWS
1. Before anything else, go to AWS Billing > Budgets and create a $0 budget alert to your email.
2. Install the AWS SAM CLI and run `sam deploy --guided` in this folder. `template.yaml` creates the DynamoDB table `farm-readings`, the Lambda (write access to that one table only) and an HTTP API with POST /readings, capped at 5 requests a second.
3. `python sensor_sim.py --endpoint <ReadingsUrl from the deploy output>`
4. Take a screenshot, then run `sam delete` to remove everything.

## Project layout
```
lambda/          the Lambda function (the only code that gets deployed)
template.yaml    AWS SAM template: table, Lambda, API with the request cap
sensor_sim.py    fake farm sensors, writes to SQLite or sends to the API
local_api.py     local stand-in for API Gateway, with SQLite as the table
throttle.py      the API's request cap rebuilt locally
throttle_experiment.py   the four-way cap test above
dashboard.py     Streamlit dashboard
tests/           tests/test_lambda.py and tests/test_throttle.py, no AWS needed
results/         saved experiment output
assets/          banner and dashboard screenshots
```
The `lambda_function.py` in the root is an old stub and isn't used.

## Next steps
- [x] Phase 1 running + screenshot
- [x] Lambda code + local test (lambda/lambda_function.py, tests/test_lambda.py)
- [x] Phase 2 dry run locally (local_api.py)
- [x] Deploy template (template.yaml, passes cfn-lint)
- [x] Request cap tested locally (throttle_experiment.py)
- [ ] Budget alert set
- [ ] Phase 2 deployed
