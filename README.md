# Agritech on AWS (Free Tier)

![Banner](assets/banner.png)

Side note: I made the banner above in Blender, from this project's own numbers. No AI images.

A small working slice of the Millennium Agritech design. Fake farm sensors send readings to an API, a Lambda checks each one and stores it, and a dashboard plots them.

![Dashboard](out/dashboard.png)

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
.venv\Scripts\python test_lambda.py
.venv\Scripts\python local_api.py
.venv\Scripts\python sensor_sim.py --readings 100 --endpoint http://127.0.0.1:8600/readings
```
Use 127.0.0.1, not localhost. On Windows, localhost tries IPv6 first and adds about 2 s to every request (measured 2.11 s vs 0.015 s).

Result on 2026-12-11: 300 readings sent, 300 stored, 7.7 s total. Four bad requests (missing fields, humidity 150, null timestamp, broken JSON) all came back as 400 and nothing was stored.

## Phase 2: AWS
1. Before anything else, go to AWS Billing > Budgets and create a $0 budget alert to your email.
2. Install the AWS SAM CLI and run `sam deploy --guided` in this folder. `template.yaml` creates the DynamoDB table `farm-readings`, the Lambda (write access to that one table only) and an HTTP API with POST /readings, capped at 5 requests a second.
3. `python sensor_sim.py --endpoint <ReadingsUrl from the deploy output>`
4. Take a screenshot, then run `sam delete` to remove everything.

The Lambda lives in `lambda/` so the deploy package holds only that file. The `lambda_function.py` in this folder is an old stub and isn't used.

## Next steps
- [x] Phase 1 running + screenshot
- [x] Lambda code + local test (lambda/lambda_function.py, test_lambda.py)
- [x] Phase 2 dry run locally (local_api.py)
- [x] Deploy template (template.yaml, passes cfn-lint)
- [ ] Budget alert set
- [ ] Phase 2 deployed
