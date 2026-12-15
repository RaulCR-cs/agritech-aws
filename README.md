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
The deployed API allows 5 requests a second with a burst of 10, and the simulator sends as fast as it can. So I rebuilt the cap locally (`throttle.py`, a token bucket that reads its numbers from `template.yaml`) and sent the same 300 readings four ways (`experiments/throttle_experiment.py`, results in `results/throttle.json`):

| How it sends | Stored | Lost | Requests | Time |
|---|---|---|---|---|
| As fast as possible, no retries | 18 | 282 | 300 | 1.7 s |
| Retry a 429 with a random, growing wait | 300 | 0 | 649 | 58.0 s |
| Paced at 5 a second | 300 | 0 | 300 | 59.8 s |
| Paced at 4.5 a second | 300 | 0 | 300 | 66.5 s |

Without retries, 94% of the readings were refused. Retries saved all of them but took twice the requests. Pacing at the cap got everything through with no wasted requests and took about as long, so the simulator now has a `--rate` option, and it still retries 429s, server errors and dropped connections (never a 400, since that reading is bad). `python local_api.py --throttle` turns the cap on for the dry run.

## How many sensors can the cap carry?
The cap test above was one simulator sending a backlog. A real farm has many sensors, each sending one reading every 5 minutes. At 5 a second the API takes up to 1,500 requests per 5 minutes, so on paper it holds 1,500 sensors. That only works if they take turns. Sensors with synced clocks all wake at :00 and hit the API in the same second.

`experiments/fleet_experiment.py` simulates one 5 minute round for fleets of 10 to 1,500 sensors and three send times: all at :00, each at its own second in the first 30 s, or each at its own second across the full 5 minutes. The cap is the same token bucket the local API uses, on a simulated clock, and the retries are the simulator's own (5 retries, waits starting at 0.2 s). Each point is the average of 30 runs, saved in `results/fleet.json`.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/fleet-dark.png">
  <img alt="Line chart of readings lost against fleet size for three send times. With every sensor sending at :00, 4.3% are lost at 25 sensors, 64.4% at 100 and 97.5% at 1,500. Spread over 30 s, nothing is lost up to 100 sensors, then 16.9% at 200 and 87.8% at 1,500. Spread over 5 minutes, nothing is lost up to 1,200 sensors and 2.5% at 1,500." src="assets/fleet.png">
</picture>

| Sensors | All at :00, lost | Spread over 30 s, lost | Spread over 5 min, lost |
|---|---|---|---|
| 25 | 4.3% | 0% | 0% |
| 50 | 33.5% | 0% | 0% |
| 100 | 64.4% | 0% | 0% |
| 200 | 81.6% | 16.9% | 0% |
| 400 | 90.7% | 56.3% | 0% |
| 1,200 | 96.8% | 84.9% | 0.02% |
| 1,500 | 97.5% | 87.8% | 2.5% |

With every sensor at :00, the API starts losing readings at 25 sensors and loses most of them by 100, even though it has room for 1,500. The reason is in the retries. Five retries with these waits add up to about 6 seconds at most, so a sensor gives up quickly, and in 6 seconds the cap lets through 10 + 5 × 6 = 40 requests. 100 sensors at once also send 5.3 requests per reading, so the retries add load right when the API is full. Spreading the same sensors over the full 5 minutes loses nothing up to 1,200 sensors. At 1,500, where the fleet needs the whole cap, 2.5% are still lost because random slots sometimes bunch up.

The fix is `report_offset()` in `sensor_sim.py`. Each sensor hashes its own id to pick a second within the 5 minutes and always sends at that second, so the fleet spreads out without any sensor knowing about the others.

To check the simulation, the experiment also runs real sensors as threads against `local_api.py` over HTTP with the cap on. 100 sensors at :00 lost 59%, 56% and 59% in three runs, against 64.4% simulated. 200 sensors spread over 30 s lost 17%, 16.5% and 16.5%, against 16.9%. The real runs lose a little less when everything arrives at once because the local server answers one request at a time: it took about 2 s to answer the first wave of 100, and the bucket refilled during that time. API Gateway answers requests side by side, so the simulation is probably closer to what AWS would do.

```
python -m experiments.fleet_experiment    # about 2.5 minutes, most of it the real HTTP check
python chart_fleet.py
```

## What if sensors keep the readings the API refused?
In the fleet test a reading was gone once its retries ran out. The obvious fix is to keep it on the sensor and send it again next round. So `experiments/backlog_experiment.py` runs 24 rounds in a row (two hours) where each sensor adds its new reading to a queue and sends the queue oldest first, one request per reading, with the usual retries. When a reading runs out of retries the sensor stops and tries again at its next slot. The cap, retries and send times are the same as in the fleet test. Each point is the average of 10 runs, saved in `results/backlog.json`.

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

Keeping readings helps a small synced fleet. At 50 sensors the queues stop growing after about an hour at 2.1 readings each, so nothing is lost and the typical reading arrives one round late. At 100 the queues never stop growing: each sensor holds 9.4 readings after two hours and is still adding about 0.25 a round.

The API is not full when this happens. 100 synced sensors used 4% of the cap. Every round the wave at :00 empties the bucket, the sensors run out of retries within seconds, and then almost nobody sends until the next :00. A longer queue only makes each wave a little longer. Spread over 5 minutes, fleets of up to 800 sensors held nothing, and 1,200 sensors ended with about one reading waiting across the whole fleet.

At 1,500 sensors spread over 5 minutes the fleet needs the whole cap. Keeping readings meant none were thrown away, but 2.6% were still waiting at the end, and the queue grew by about 0.03 readings per sensor every round without ever shrinking. There is no spare room in the cap to send the extra readings. Keeping readings is only safe below the cap, and the send slot from `report_offset()` is what gets a fleet there.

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
experiments/     throttle_experiment.py (the four-way cap test), fleet_experiment.py (the fleet test)
                 and backlog_experiment.py (sensors that keep refused readings)
chart_fleet.py   draws assets/fleet.png and assets/fleet-dark.png from results/fleet.json
chart_backlog.py draws assets/backlog.png and assets/backlog-dark.png from results/backlog.json
dashboard.py     Streamlit dashboard
tests/           test_lambda.py, test_throttle.py, test_fleet.py and test_backlog.py, no AWS needed
results/         saved experiment output
assets/          banner, dashboard screenshots and charts
```
The `lambda_function.py` in the root is an old stub and isn't used.

## Next steps
- [x] Phase 1 running + screenshot
- [x] Lambda code + local test (lambda/lambda_function.py, tests/test_lambda.py)
- [x] Phase 2 dry run locally (local_api.py)
- [x] Deploy template (template.yaml, passes cfn-lint)
- [x] Request cap tested locally (experiments/throttle_experiment.py)
- [x] Fleet test: how many sensors the cap carries, synced against spread out (experiments/fleet_experiment.py)
- [x] Sensors keep readings the API refused and resend them in the next round, then rerun the fleet test (experiments/backlog_experiment.py)
- [ ] Send a sensor's held readings in one request (the Lambda takes a list), then rerun the backlog test
- [ ] Bring the held readings into `sensor_sim.py` itself, saved to disk so a restart doesn't lose them
- [ ] Budget alert set
- [ ] Phase 2 deployed
