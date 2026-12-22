# Ridgeline Quote Desk

Turns incoming requests for quotes (RFQs) into validated draft line items matched to Ridgeline part numbers, so a quote specialist reviews a draft instead of re-typing it. It never sets prices and never sends anything to a customer.

## Repository

https://github.com/grillhub/ridgeline-quote-desk

| Path | Purpose |
|---|---|
| `main.py` | Runs the pipeline on `rfqs/` and writes `outputs/` |
| `evaluate.py` | Scores `outputs/` and writes `evaluation/results.json`; the only code that reads the answer keys |
| `ridgeline/` | Extractors, spec parser, matcher, schemas and settings |
| `tests/` | Automated tests |

## How to Run

Run everything from the repository root. Developed and tested with Python 3.13 on Windows.

**1. Set up**

```bash
python -m venv .venv
.venv\Scripts\activate           # Windows
source .venv/bin/activate        # macOS or Linux
python -m pip install -r requirements.txt
```

No API keys or environment variables are needed, so `.env.example` is empty.

**2. Run the pipeline**

```bash
python main.py                   # summary table, writes outputs/
python main.py --details         # also lists every line with its flags
```

**3. Evaluate**

The answer keys are not in this repository. Copy the `answer_key/` folder from the data pack into the repository root first (it is git-ignored).

```bash
python evaluate.py               # prints metrics, writes evaluation/results.json
```

**4. Test and check**

```bash
python -m unittest discover -s tests -t .
python check_submission.py
```

The tests don't need the answer keys.

**Changing the review threshold**

```bash
python main.py --threshold 0.90 --output ../outputs_trial
```

This is for trials. To change it permanently, edit `REVIEW_THRESHOLD` in `ridgeline/config.py`, then rerun `main.py` and `evaluate.py`. The evaluation stops with an error if the drafts don't follow the configured threshold.

## Approach

**The decision that matters most: a wrong part number is worse than no part number.** The pipeline proposes a part only when exactly one product fits. Anything uncertain is left blank or sent to review with the reason.

**How a request becomes a draft**

1. **Extract.** Email text is parsed with rules, PDF tables with pdfplumber and Excel with openpyxl. Table columns are found by their heading, not their position, so a reordered layout still works. In forwarded threads, later replies revise the original list, and every revised line goes to review.
2. **Validate.** Pydantic schemas check every draft. An unreadable file or line becomes a flagged entry; it is never dropped or guessed.
3. **Identify the customer** by company name and sender domain. If they disagree or nothing matches, the customer is left blank.
4. **Match** each line in this order:

   | Order | Method | Starting confidence |
   |---|---|---|
   | 1 | Exact Ridgeline part number | 0.99 |
   | 2 | Cross-reference sheet | 0.97 |
   | 3 | Description | 0.92, plus up to 0.03 for similar wording |

5. **Check the unit** against how the product is sold. "6 pails" of a product sold by the pail becomes 6 `EA`. A bare "300" for bolts sold in boxes of 100 is flagged, because it could mean pieces or boxes.

**Specs before similarity.** To text matching, 6204 and 6205 bearings look almost identical. The matcher therefore compares specs such as size, grade, seal and material first, and any conflict rules a product out. RapidFuzz only adjusts confidence, orders suggestions and handles product types without spec rules, which always go to review at the default threshold.

**Confidence and review.** Confidence drops for old cross-reference rows, unknown competitor numbers and specs the customer didn't state. A line goes to review if any of these is true:

- Confidence is below 0.85.
- The part number or quantity is missing.
- It has a review flag, for example a discontinued part, two possible mappings, a unit mismatch, a missing essential spec, or wording or a customer remark the product description doesn't explain.

Discontinued parts are replaced only through the catalogue's `replaced_by` link, and always reviewed. Phrases like "same as last order" stay unmatched because no order history is available.

**Stub: the handwritten photo (`rfq_04`).** The image is not read. Its draft has one line flagged `stub`, sent to review with the reason. Production would use OCR or a vision model.

**Model provider and region: none.** Everything runs locally, with no external model or API, so no customer data leaves the machine.

**Trade-offs**

| Choice | Benefit | Cost |
|---|---|---|
| Rules instead of an LLM | Repeatable, explainable, no per-call cost | Unusual wording goes to review or can be missed |
| Specs written per product type | Prevents near-miss matches | 23 types cover 166 of the 200 sample products; more are needed for the full catalogue |
| Unexplained words trigger review | Catches products the rules don't know | Some correct matches are reviewed unnecessarily |

## Evaluation

**Results** on the three labelled RFQs: 19 lines, 17 of which have a matching product. Source: `evaluation/results.json`.

| Metric | Definition | Result |
|---|---|---|
| Extraction accuracy | Lines with the right quantity and unit ÷ (expected + extra lines) | 100% |
| Match precision | Right part numbers ÷ part numbers proposed | 100% (17 of 17) |
| Match recall | Right part numbers ÷ lines that have one in the key | 100% (17 of 17) |
| F1 | Harmonic mean of precision and recall | 100% |
| Quantity / unit accuracy | Right value ÷ expected lines | 100% / 100% |
| Customer accuracy | Right customer ÷ RFQs | 100% (3 of 3) |
| Human review rate | Lines sent to review ÷ draft lines | 21.1% (4 of 19) |
| Wrong matches escaping review | Wrong part proposed and not flagged | 0 |
| Missing / extra lines | Lines not paired with the key | 0 / 0 |

Lines are paired with the key by wording and order, never by part number. The first run scored 94.7% on extraction: one line kept the customer's `PAIL` instead of the catalogue's `EA`. That was fixed with a general rule, so the final score is not an unbiased one.

**Threshold: 0.85.** Precision and recall below count only lines that skip review.

| Threshold | Precision | Recall | Lines to review | Wrong, escaping |
|---|---|---|---|---|
| 0.70, 0.75, 0.80 | 100% | 88.2% | 4 | 0 |
| **0.85** | 100% | 88.2% | 4 | 0 |
| 0.90 | 100% | 82.4% | 5 | 0 |
| 0.95 | 100% | 29.4% | 14 | 0 |

No match was wrong at any setting, so the labelled data alone cannot choose a threshold. The stress tests below decided it. At 0.80, three matches resting only on old or unverified cross-reference rows skipped review. At 0.85 none did, at no extra review cost on the labelled lines. At 0.95, review work more than triples.

**Stress tests (synthetic, not part of the metrics above).** We wrote requests designed to cause wrong matches and judged the right answers ourselves:

| Batch | Requests | Unsafe matches that skipped review |
|---|---|---|
| 1, before fixes | 81 | 23 |
| 2, new requests after those fixes | 74 | 2 |
| 3, new requests in the final audit | 40 | 2 |
| All, after all fixes | 195 | 0 |

Batch 1 showed that unknown words were ignored, so lock washers matched flat washers. Unknown words now trigger review. The audit also tried ten unusual email layouts and found requests that could be missed without a flag, such as an extra item typed below a bulleted list or a "(cancel this one)" remark. Both now go to review. These were one-off checks; representative cases are kept in `tests/`. After the fixes, none of the batches is an unseen test, and each new one found something, so expect more gaps.

**What these numbers don't show**

- 17 correct out of 17 only supports a true precision of about 84% or more (95% confidence).
- Photos, email threads and messy requests have no answer key.
- The catalogue is a 200-product sample of 40,000. Expect lower accuracy in production.
- Confidence scores are judgement-based, not calibrated probabilities.

**Growing the evaluation set**

1. Pair past RFQs with their approved quotes and use the quoted parts as draft labels.
2. Have specialists verify a sample, because quotes can include substitutions or later changes.
3. Balance the set across formats, customers and product types, and include known failures.
4. Hold back a set of recent RFQs that is never used for tuning.
5. Add reviewer corrections continuously, then use the larger set to calibrate confidence and reset the threshold.

## Production

Green is implemented in this repository. Orange (dashed) is proposed. Grey is an existing Ridgeline system.

```mermaid
flowchart TD
    subgraph US["US region only"]
        INBOX["Quotes mailbox<br/>email and attachments"] --> STORE["Encrypted storage<br/>original files"]
        STORE --> QUEUE["Processing queue<br/>retries and failed-job queue"]
        QUEUE --> TYPE{"File type"}
        TYPE -->|"Email, PDF table, Excel"| EXTRACT["Document extraction"]
        TYPE -->|"Photo or scan"| OCR["OCR service"]
        OCR --> VALIDATE["Schema validation"]
        EXTRACT --> VALIDATE
        VALIDATE --> MATCH["Catalogue and<br/>cross-reference matching"]
        MATCH --> SCORE["Confidence score<br/>and review flags"]
        VALIDATE -->|"Unreadable: flagged, never guessed"| REVIEW
        SCORE --> REVIEW["Review screen<br/>uncertain lines first"]
        REVIEW --> PRICE["Existing pricing and<br/>inventory systems"]
        PRICE --> APPROVE{"Specialist approves<br/>every quote"}
        APPROVE -->|"Changes needed"| REVIEW
        APPROVE -->|"Approved"| SEND["Specialist sends quote"]
        REVIEW --> FEEDBACK["Reviewer corrections"]
        FEEDBACK --> LABELS["Labelled evaluation set"]
        FEEDBACK -->|"Approved mapping updates"| MATCH
        SCORE --> MONITOR["Monitoring and alerts"]
        QUEUE --> MONITOR
        FEEDBACK --> MONITOR
    end

    classDef built fill:#d5f0dc,stroke:#2e7d4f,color:#12351f
    classDef proposed fill:#ffe9cc,stroke:#c77700,color:#4a2c00,stroke-dasharray:5 3
    classDef existing fill:#e4e6ea,stroke:#6b7280,color:#1f2937
    class TYPE,EXTRACT,VALIDATE,MATCH,SCORE built
    class STORE,QUEUE,OCR,REVIEW,APPROVE,FEEDBACK,LABELS,MONITOR proposed
    class INBOX,PRICE,SEND existing
```

| | Implemented | Proposed |
|---|---|---|
| Intake | Reads files from a folder | Mailbox, storage, queue |
| Extraction | Email, PDF tables, Excel | OCR for photos and scans |
| Review | Flags, reasons and JSON drafts | Review screen, approval step, audit log |
| Quality | Offline evaluation and tests | Monitoring, alerts, correction capture |

**1. Extraction failures and new formats**

- Today, a file that can't be read becomes one flagged line, and the other RFQs still run. Unfamiliar column names or unclear lines are flagged, not guessed.
- Proposed: retry temporary failures, then move the job to a failed queue. A specialist always gets the original file.
- Proposed: group failures by sender and layout, so a new format is noticed and added as a test before support ships. The previous RPA bot failed when formats changed.

**2. Monitoring and alerts** (proposed; starting values, to be tuned after a baseline period)

| Measure | Alert when |
|---|---|
| Unflagged lines corrected by a specialist | More than 1% in a week; review every case |
| Files that can't be read | More than 5% in a day, or 3 in a row from one sender |
| Review rate | 10 points above its 4-week average |
| Unknown competitor part numbers | 50% above the weekly average |
| Oldest waiting RFQ | More than 15 minutes in the queue |

**3. Cost and latency per RFQ**

Measured locally on a laptop (Intel i5-10310U), processing time only:

| | 200 products | 40,000 rows* |
|---|---|---|
| Average over the 6 sample RFQs | 11 ms | 82 ms |
| Slowest sample RFQ | 47 ms (PDF) | 225 ms (Excel, 8 lines) |
| Startup, once | 39 ms | 2.7 s |

*The sample products repeated to 40,000 rows. This measures speed, not accuracy.

Estimated cost, not measured:

- Email, PDF and Excel: no per-call fee, because no external service is used.
- Photos and scans: about $0.13 each, assuming 2 pages at $0.065 per page for forms and tables ([Amazon Textract list price](https://aws.amazon.com/textract/pricing/), US West (Oregon), checked December 2026).
- If 25% of 400 weekly RFQs need OCR, that is about $13 a week, or $0.03 per RFQ on average. Hosting, storage and staff time are extra. OCR would also add several seconds per file; this needs measuring.
- The largest cost is people. Ridgeline reports about 75 minutes per RFQ today, or roughly 500 hours a week at 400 RFQs. The time saved has not been measured.

**4. Learning from reviewer corrections** (proposed)

- Store the original line, the draft, the correction and the reason.
- Confirmed competitor mappings go to a cross-reference owner for approval, then update the sheet with a new verified date.
- Repeated corrections become new spec rules and regression tests.
- Every change must pass the held-back evaluation set before release.

**5. With two more weeks**

1. Label 100 or more past RFQs and calibrate the confidence scores.
2. Build the review screen with one-click corrections.
3. Add OCR for photos and scans, with every OCR line reviewed at first.
4. Load the full catalogue and add spec rules for the most-quoted product types.
5. Run alongside specialists on live RFQs, comparing drafts with their quotes before anyone relies on them.

**Data residency, security and scale**

- **Residency:** keep storage, queue, processing, logs, backups and OCR in US regions, and block other regions by policy. Opt out of any vendor use of customer content for service improvement, since that can move data between regions.
- **Security:** encrypt data in transit and at rest, use company sign-in with least-privilege roles, keep secrets in a managed vault, record who approved each quote, and set a retention period. Treat attachments as untrusted: scan them, limit their size and process them in isolation.
- **Volume:** at the measured 82 ms average, 400 RFQs take under a minute of processing a week. One small worker is enough; the queue handles bursts and restarts.
- **Catalogue:** matching currently checks every product for each line. Indexing products by type would keep it fast as the catalogue grows. The harder work at 40,000 products is accuracy: more spec rules and more labels.
- **Prices:** pricing and stock come only from existing systems. The pipeline doesn't load the price column, and nothing is sent without a specialist's approval.
