# Agritech on AWS (Free Tier)

[![tests](https://github.com/RaulCR-cs/agritech-aws/actions/workflows/tests.yml/badge.svg)](https://github.com/RaulCR-cs/agritech-aws/actions/workflows/tests.yml)

![Banner](assets/banner.png)

Side note: I made the banner above in Blender, from this project's own numbers. No AI images.

A small working slice of the Millennium Agritech design. Fake farm sensors send readings to an API, where a Lambda checks each one and stores it. A dashboard plots readings saved on my own computer.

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

## What happens at 5 requests a second
The real API is set to 5 requests a second (AWS treats that as a target, so a few extra can get through), and the simulator sends as fast as it can. So I copied that limit locally (`throttle.py`) and sent the same 300 readings four ways (`experiments/throttle_experiment.py`):

| How it sends | Stored | Lost | Requests | Time |
|---|---|---|---|---|
| As fast as possible, no retries | 18 | 282 | 300 | 1.7 s |
| Retry a refused request after a random, growing wait | 300 | 0 | 649 | 58.0 s |
| Paced at 5 a second | 300 | 0 | 300 | 59.8 s |
| Paced at 4.5 a second | 300 | 0 | 300 | 66.5 s |

Without retries 94% got refused. Retries saved all of them but took twice the requests. Just sending at 5 a second got everything through in about the same time, so the simulator has a `--rate` option now.

## How many sensors can the API handle?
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

I also checked the sim with real HTTP requests to the local API, though the sensors are still made up by the script. 100 at :00 lost about 58% for real against 64.4% simulated, and 200 over 30 s lost about 16.7% against 16.9%, so the sim's about right.

```
python -m experiments.fleet_experiment    # about 2.5 minutes, most of it the real HTTP check
python chart_fleet.py
```

## What if sensors keep the readings the API refused?
In the fleet test a reading was gone once its retries ran out. Now a sensor keeps it and tries again next round. The API also takes up to 25 readings in one request, so everything a sensor is holding can go at once. `experiments/backlog_experiment.py` runs two hours of this, sending one reading per request and then batched.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/backlog-dark.png">
  <img alt="Line chart of readings each sensor is still holding over two hours, with every sensor sending at :00. Sending one at a time, 200 sensors climb to 15.7 each and 100 sensors climb to 9.4, both still rising. Batched, 200 sensors climb to 5.6 and are still creeping up, and 100 sensors level off at about 2.2." src="assets/backlog.png">
</picture>

| Fleet | Throw away: lost | Keep, one at a time: unsent after 2 hours | Keep, batched: unsent after 2 hours | Batched: typical wait |
|---|---|---|---|---|
| 50 at :00 | 33.4% | 8.8% | 2.6% | 3 s |
| 100 at :00 | 64.5% | 39.3% | 9.3% | 5 min |
| 200 at :00 | 81.7% | 65.3% | 23.5% | 10 min |
| 200 over 30 s | 17.0% | 12.7% | 1.0% | 0 s |
| 1,500 over 5 min | 3.1% | 2.6% | 0.2% | 0 s |

Batching helps every fleet in the table. 100 sensors at :00 go from 39.3% unsent to 9.3%, and their pile stops growing.

It doesn't fix the rush at :00 though. Those 100 sensors only used 2.4% of the limit, because the API still refuses most of them and they give up within seconds. Spreading the sends out still matters most: 1,500 batched sensors spread over 5 minutes end with 0.2% unsent.

Each sensor keeps at most 288 readings (a day's worth) and then drops the oldest, but no pile got that big in this test.

```
python -m experiments.backlog_experiment    # about 2 minutes
python chart_backlog.py
```

## What if the sensor script restarts?
The last test kept unsent readings in memory, so a crash or a reboot would lose them. In live mode `sensor_sim.py` now saves each reading to `held.db` before sending it and crosses it off once the API has taken it. Each saved reading remembers which endpoint it was going to, so a run aimed somewhere else leaves it alone and says how many are still waiting. If the API answers 400 without saying which readings were bad, that batch is set aside in the same file and isn't sent again.

To test that, `experiments/restart_experiment.py` runs the sensors as their own process, takes the internet away for 3 hours, and kills the process three times. The sensors send over real HTTP on a sped up clock.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/restart-dark.png">
  <img alt="Line chart of readings waiting to be sent over 6 hours, with the internet down from hour 1 to hour 4 and three restarts. Kept in memory, the pile drops to zero at each of the first two restarts, losing 38 and then 53 readings, and 125 of 216 arrive. Saved to a file, it climbs to 108 and all 216 arrive." src="assets/restart.png">
</picture>

It also kills the script 500 times at random moments while the link drops in and out, then lets it finish. Each version gets the same number of kills, and the ones that write faster get through more readings between them.

| Held readings | Taken | Lost | Sent twice |
|---|---|---|---|
| In memory | 4,144 | 1,300 | 0 |
| File, SQLite's default journal | 1,556 | 179 | 278 |
| File, write ahead log | 2,578 | 4 | 128 |

Every reading a file lost was one the script was still writing when it died, so how long a write takes matters. On my computer one save took 11.04 ms with SQLite's default journal and 3.14 ms with a write ahead log, so the simulator uses the log. It also sets `synchronous=FULL`, which [SQLite's docs](https://www.sqlite.org/pragma.html#pragma_synchronous) say keeps a saved reading through a power cut. I haven't tested a real power cut.

Readings get sent twice when the script dies after the API has stored them but before they're crossed off. The table is keyed on sensor and time, so the second copy overwrites the first.

The kills run on a clock 30,000 times fast, so they land during a write far more often than they would on a farm. The counts are good for comparing the three versions and don't say how often a real sensor would lose a reading. Readings left in `held.db` go out the next time you run with the same `--endpoint`, and `--held FILE` picks a different file. A file saved before this change doesn't say where its readings were going, so add `--claim-held` once to send them.

```
python -m experiments.restart_experiment    # about 9 minutes
python chart_restart.py
python tests/test_restart.py                # stops the sender at every step and restarts it
python tests/test_held.py                   # who gets a saved reading, and what a 400 does
```

## Phase 2: AWS
1. Before anything else, go to AWS Billing > Budgets and create a $0 budget alert to your email. It warns you, it doesn't stop the spending.
2. Install the AWS SAM CLI and run `sam deploy --guided` in this folder. `template.yaml` creates the DynamoDB table `farm-readings`, the Lambda (write access to that one table only) and an HTTP API with POST /readings, set to 5 requests a second. That slows things down but isn't a limit on the bill. A request is one reading or a list of up to 25.
3. `python sensor_sim.py --endpoint <ReadingsUrl from the deploy output>`
4. Take a screenshot, then run `sam delete` to remove everything.

## Project layout
```
lambda/          the Lambda function (the only code that gets deployed)
template.yaml    AWS SAM template: table, Lambda, API with the rate limit
sensor_sim.py    fake farm sensors, writes to SQLite or sends to the API
local_api.py     local stand-in for API Gateway, with SQLite as the table
throttle.py      the API's rate limit rebuilt locally
experiments/     the rate limit, fleet, backlog and restart tests above
chart_*.py       draw the charts from results/
dashboard.py     Streamlit dashboard
latest.py        picks the newest reading for the dashboard
tests/           no AWS needed, and one checks the numbers on this page against results/
results/         saved experiment output
assets/          banner, dashboard screenshots and charts
```
The `lambda_function.py` in the root is an old stub and isn't used.

## Next steps
- [x] Send a sensor's held readings in one request
- [x] Save held readings to disk in `sensor_sim.py` so a restart doesn't lose them
- [ ] Time how long 1,500 sensors take to send everything they held after a long outage, under the 5 a second limit
- [ ] Budget alert set
- [ ] Phase 2 deployed
