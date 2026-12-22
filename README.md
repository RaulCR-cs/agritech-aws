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
Use 127.0.0.1, not localhost. On Windows localhost adds about 2 seconds to every request.

On Dec 11 all 300 readings got stored in 7.7 s, and four broken ones (missing fields, humidity 150 and so on) got rejected like they should.

## What happens at the 5 a second cap
The real API only lets through 5 requests a second, and the simulator sends as fast as it can. So I copied that limit locally (`throttle.py`) and sent the same 300 readings four ways (`experiments/throttle_experiment.py`):

| How it sends | Stored | Lost | Requests | Time |
|---|---|---|---|---|
| As fast as possible, no retries | 18 | 282 | 300 | 1.7 s |
| Retry a refused request after a random, growing wait | 300 | 0 | 649 | 58.0 s |
| Paced at 5 a second | 300 | 0 | 300 | 59.8 s |
| Paced at 4.5 a second | 300 | 0 | 300 | 66.5 s |

Without retries 94% got refused. Retries saved all of them but took twice the requests. Just sending at 5 a second got everything through in about the same time, so the simulator has a `--rate` option now.

## How many sensors can the cap carry?
A real farm has lots of sensors, each sending a reading every 5 minutes. On paper the limit handles 1,500 of them, but only if they take turns. If their clocks are synced they all send at :00 in the same second.

`experiments/fleet_experiment.py` tries fleets of 10 to 1,500 sensors sending all at :00, spread over 30 seconds, or spread over the full 5 minutes.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/fleet-dark.png">
  <img alt="Line chart of readings lost against fleet size for three send times. With every sensor sending at :00, 4.3% are lost at 25 sensors, 64.4% at 100 and 97.5% at 1,500. Spread over 30 s, nothing is lost up to 100 sensors, then 16.9% at 200 and 87.9% at 1,500. Spread over 5 minutes, nothing is lost up to 800 sensors, then 0.02% at 1,200 and 2.5% at 1,500." src="assets/fleet.png">
</picture>

| Sensors | All at :00, lost | Spread over 30 s, lost | Spread over 5 min, lost |
|---|---|---|---|
| 25 | 4.3% | 0% | 0% |
| 50 | 33.5% | 0% | 0% |
| 100 | 64.4% | 0% | 0% |
| 200 | 81.6% | 16.9% | 0% |
| 400 | 90.7% | 56.3% | 0% |
| 1,200 | 96.8% | 84.9% | 0.02% |
| 1,500 | 97.5% | 87.9% | 2.5% |

All at :00, it starts losing readings at just 25 sensors and loses most of them by 100. A sensor gives up after about 6 seconds of retrying, and only about 40 requests get through in 6 seconds. Spread over 5 minutes, 1,200 sensors only lost 7 readings out of 36,000.

So in live mode (`sensor_sim.py --live 12 --endpoint <url>`) each sensor picks its own second to send at from its id, and the fleet spreads itself out.

I also ran real sensors against the local API to check the sim. 100 at :00 lost about 58% for real against 64.4% simulated, and 200 over 30 s lost about 16.7% against 16.9%, so the sim's about right.

```
python -m experiments.fleet_experiment    # about 2.5 minutes, most of it the real HTTP check
python chart_fleet.py
```

## What if sensors keep the readings the API refused?
In the fleet test a reading was gone once its retries ran out. The obvious fix is to keep it and send it again next round, so `experiments/backlog_experiment.py` runs two hours of that.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/backlog-dark.png">
  <img alt="Line chart of readings each sensor is still holding over two hours. 200 sensors at :00 climb to 15.7 each and 100 sensors at :00 climb to 9.4, both still rising. 50 sensors at :00 level off at about 2.1. 1,500 sensors spread over 5 minutes climb slowly to 0.6." src="assets/backlog.png">
</picture>

| Fleet | Throw away (today) | Keep: sent within 2 hours | Keep: still waiting at the end | Keep: typical wait |
|---|---|---|---|---|
| 50 at :00 | 33.4% lost | 91.2% | 8.8% | 5 min |
| 100 at :00 | 64.5% lost | 60.7% | 39.3% | 15 min |
| 200 at :00 | 81.7% lost | 34.8% | 65.3% | 20 min |
| 200 over 30 s | 17.0% lost | 87.4% | 12.7% | 4 s |
| 1,500 over 5 min | 3.1% lost | 97.4% | 2.6% | 0 s |

It helps a small synced fleet. At 50 sensors the pile levels off after about an hour and nothing's lost. At 100 it was still growing when the two hours ran out.

The API's barely being used though. 100 synced sensors only used 4% of it. They all pile in at :00, give up within seconds, and then nobody sends anything until the next :00.

At 1,500 spread out sensors there's no spare room left, and the pile was still growing slowly after two hours. Each sensor keeps at most 288 readings (a day's worth) and then drops the oldest, but no pile got that big in this test. Keeping readings only works when the fleet's under the limit, and spreading them out is what gets it there.

```
python -m experiments.backlog_experiment    # about 3 minutes
python chart_backlog.py
```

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
experiments/     the rate limit, fleet and backlog tests above
chart_*.py       draw the charts from results/
dashboard.py     Streamlit dashboard
tests/           no AWS needed, and one checks the numbers on this page against results/
results/         saved experiment output
assets/          banner, dashboard screenshots and charts
```
The `lambda_function.py` in the root is an old stub and isn't used.

## Next steps
- [x] Phase 1 running + screenshot
- [x] Lambda code + local test (lambda/lambda_function.py, tests/test_lambda.py)
- [x] Phase 2 dry run locally (local_api.py)
- [x] Deploy template (template.yaml)
- [x] Request cap tested locally (experiments/throttle_experiment.py)
- [x] Fleet test: how many sensors the cap carries, synced against spread out (experiments/fleet_experiment.py)
- [x] Sensors keep refused readings and resend them (experiments/backlog_experiment.py)
- [ ] Send a sensor's held readings in one request
- [ ] Save held readings to disk in `sensor_sim.py` so a restart doesn't lose them
- [ ] Budget alert set
- [ ] Phase 2 deployed
