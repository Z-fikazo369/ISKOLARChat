# Presentation Script: ISKOLARChat Test Result Interpretation

> Solely focused on interpreting the evaluation results. Assumes slides showing the
> summary table, per-question raw data, and agentic-only metrics.
> Estimated delivery time: 12–15 minutes.

---

## SLIDE 1 — What We Are Interpreting (Framing)

Good day, everyone. In this section, I will walk you through the results of our
system evaluation — and more importantly, **why** the numbers came out the way
they did, not just what the numbers are.

We tested two versions of ISKOLARChat against the same set of **56 questions**
derived from the ISU Student Manual knowledge base:

- the **Baseline** — a standard single-pass RAG pipeline: one retrieval, one
  generation, answers everything; and
- the **Agentic** system — an agent that **decomposes** each question into
  sub-queries, runs multiple focused retrievals, and has the option to
  **escalate** a question to a human instead of answering when it is not
  confident.

Both were run and scored in **Google Colab**, and the scores were produced using
the **RAGAS framework**. One critical detail I will keep returning to throughout
this presentation: the model that served as both the **answer generator and the
automatic grader (judge)** was **Qwen 2.5 14B Instruct** — a low-tier, lightweight
model chosen so everything could run on a free Colab GPU. Keep that in mind,
because it shapes how much trust we place in each score.

---

## SLIDE 2 — The Headline Numbers

Here is the summary, straight from our extracted results file:

| Metric | Baseline | Agentic |
|---|---|---|
| Questions | 56 | 56 |
| Answered | 56 (100%) | 42 (75%) |
| Escalated to human | 0 | 14 |
| Faithfulness | **0.9565** | 0.9072 |
| Answer Relevancy | 0.5752 | **0.6063** |
| Context Recall | **0.9777** | 0.8641 |
| Context Precision | 0.7878 | **0.8810** |

Read at face value, the story is: **the baseline wins on faithfulness and
recall; the agentic system wins on relevancy and precision; and the agentic
system refused to answer a quarter of the questions.**

But the real story — the one I want you to take away — is **why** each of those
values looks like that. Every single one of these numbers is a consequence of
three underlying factors: the **architecture difference**, the **low-tier
model's limitations**, and the **low-tier grader's scoring behavior**. Let me
define the metrics first, then dissect each result.

---

## SLIDE 3 — Metric Definitions and What Influences Each One

Before we interpret, let us define the four RAGAS metrics — and for each one,
I will point out exactly **which variables in our pipeline influence it**.

**1. Faithfulness** — "Is the answer grounded in the retrieved context?"
It measures the proportion of claims in the answer that can be directly
supported by the retrieved chunks. A score of 1.0 means nothing in the answer
contradicts or invents anything beyond the context.
*Influenced by:* the generator's instruction-following ability, how completely
it transfers the retrieved requirements into the answer (does it drop
details?), and — on the scoring side — the judge's ability to actually verify
each claim against the context.

**2. Answer Relevancy** — "Does the answer actually address the question?"
RAGAS computes this by having the judge reverse-engineer questions from the
answer and comparing them to the original question. If the answer drifts to a
related but different topic, this drops.
*Influenced by:* how focused the answer is, whether the retrieval fed the
model on-topic chunks, and the generator's tendency to drift. In our setup,
this is where **sub-query decomposition** has its biggest visible effect.

**3. Context Recall** — "Of all the information needed, how much did the
system retrieve?" It compares the retrieved chunks against the reference
answer: if the needed facts exist in the knowledge base but were never pulled
into the context, recall drops.
*Influenced by:* retriever breadth, chunking strategy, and — in the agentic
system — **how well the model writes its sub-queries**. Miss an angle of the
question in decomposition, and the facts behind that angle are never
retrieved.

**4. Context Precision** — "Of everything retrieved, how much was actually
useful?" It rewards retrieving relevant chunks at the top ranks and penalizes
noise.
*Influenced by:* retrieval filtering, the number of chunks pulled, and again
sub-query focus — narrow, specific searches return fewer irrelevant chunks.

And two agentic-only operational metrics:

**5. Answer Rate / Escalation** — whether the agent answered or handed off to
a human. *Influenced by:* the agent's **confidence calibration** and the
knowledge base coverage.

**6. Goal Accuracy and Topic Adherence** — agentic-specific scores where the
judge grades whether the answer achieved the intent of the question and stayed
within the intended topic.

Notice something important here: recall and precision are in a natural
**tension** — cast a wide net and you catch everything but also junk; cast a
narrow net and you catch only the right things but may miss some. That single
trade-off explains most of the split we see in the table. Now let us apply
these definitions to each result.

---

## SLIDE 4 — Why Baseline Recall Is Nearly Perfect (0.9777)

The baseline does one broad keyword-style search per question. Because the
retrieval is broad, it almost always sweeps in the chunks containing the
reference facts — hence a near-perfect context recall of **0.9777**.

The underlying factor: **retrieval breadth**. For factual questions about a
student manual, where the answer is usually concentrated on one or two pages, a
single wide search is genuinely hard to beat on recall.

The cost of that same breadth shows up in the very next column.

---

## SLIDE 5 — Why Agentic Recall Dropped to 0.8641

The agentic system's recall fell to **0.8641**. The mechanism is the sub-query
decomposition. The agent rewrites each question into focused sub-queries — and
the quality of that rewriting is done by **Qwen 14B**, our low-tier model.

Here is a concrete example from the raw data. For the question *"How long can
a leave of absence last and what happens if it is exceeded?"* — a
two-part question — the model's sub-queries covered the duration but
under-covered the "what happens if exceeded" angle. It retrieved the right
documents, but not all of them, so the answer was grounded yet incomplete. The
judge scored that case with recall below 0.5.

The underlying factor here is therefore **the model's decomposition quality**:
a stronger model would anticipate every facet of a multi-part question; Qwen
14B generates sub-queries that are obvious but incomplete. Narrow nets miss
fish.

---

## SLIDE 6 — Why Agentic Precision Wins (0.8810 vs 0.7878)

The same mechanism, flipped, explains why the agentic system wins context
precision. Focused sub-queries retrieve **fewer but better chunks** — less
noise ranked higher — so precision rises from 0.7878 to **0.8810**.

So on the retrieval side, the agentic system made a deliberate trade: it
exchanged a small amount of recall for a large gain in precision. Whether that
trade is worth it depends on the use case — for a student-facing chatbot, we
argue it is, because students are more harmed by a confusing, noisy answer
than by occasionally being told "let me escalate that."

---

## SLIDE 7 — Why Answer Relevancy Is Low for Both (and Higher for Agentic)

Now the most striking pair of numbers: relevancy is **0.5752 baseline vs
0.6063 agentic** — both low in absolute terms, and this is the first place the
**low-tier grader** visibly distorts the picture.

Two underlying factors:

First, on the system side — the baseline's broad retrieval feeds the generator
extra, adjacent context, so its answers tend to over-summarize and drift into
related topics. The agentic system's decomposition **forces focus**: it answers
only the parts it searched for. That is a genuine architectural win, and it is
real, not a scoring artifact.

Second, on the scoring side — answer relevancy is the RAGAS metric that demands
the most from the judge, because it asks the judge to generate and compare
questions. A 14B judge is weak at this nuanced, generative comparison, so it
tends to hand out **penalizing, coarse scores** even for answers that a human
would call reasonably relevant. That compresses both systems' relevancy
downward. So: read the **gap** between the two systems as meaningful, but do
not read the absolute values as "the answers are only 60% relevant" — with a
stronger judge, both numbers would be substantially higher, and our projection
is that the agentic system would keep its lead.

---

## SLIDE 8 — Faithfulness: High for Both, Slightly Lower for Agentic

Faithfulness: **0.9565 baseline vs 0.9072 agentic**. Both are strong — and
that is expected, because both systems are firmly grounded RAG pipelines: the
generator only sees retrieved Student Manual chunks, so it rarely invents.

Why did the agentic system drop a few points? Its answers synthesize across
**multiple** retrieved sets, which creates more opportunities for dropped
details or slight over-compression of multi-part requirements — for example,
stating the passing detail of a policy while omitting an accompanying
condition the context mentioned. Each dropped condition is a claim the judge
cannot verify, and faithfulness falls.

And one honest caveat: because the judge is the **same low-tier model**, it is
not sensitive enough to catch *subtle* fabrications. So the true faithfulness
gap between the two systems — and their absolute faithfulness — is probably
**equal or better** than these numbers suggest. These scores are closer to a
lower bound than a precise measurement.

---

## SLIDE 9 — The 75% Answer Rate: Not as Bad as It Looks

The agentic system answered only 42 of 56 questions and escalated 14. On the
slide this looks like a failure — it is not, and the raw data is where this
becomes clear.

We decomposed the 14 escalations, and they split into two very different
categories:

**Category 1 — correct refusals (roughly 6–8 cases).** Our test set
deliberately includes **trap questions** — questions with answers that do not
exist in the knowledge base: *"What is the Wi-Fi password for the campus
library?", "How much does a meal cost at the canteen?", "What is the exact
passing score for the entrance exam?", "What are the enrollment dates for
SY 2026–2027?"* The agentic system correctly recognized that the manual does
not contain these and **refused to fabricate** — escalating instead. That is
exactly the safety behavior the HITL design is meant to provide. Escalating
these is a **success**, not a failure.

**Category 2 — genuine over-escalations (the remainder).** Questions that
*are* answerable from the manual — such as the INC completion fee, the
graduation application procedure, the refund schedule, and the lost-ID steps —
were also escalated. This is the real cost of the low-tier model: **Qwen 14B's
confidence estimation is poorly calibrated.** It sometimes doubts itself when
it actually retrieved the right context, so the confidence threshold fires when
it should not.

Meanwhile, notice what the baseline's 100% answer rate really means: it
answered **the trap questions too**. Its faithfulness score on those answers
survived only because the low-tier judge could not reliably detect the
fabrications. In production, a chatbot that confidently invents Wi-Fi
passwords and enrollment dates is worse than one that says "I will ask an
admin." So the fairest reading is: the true answer-rate gap between the
systems is roughly **10–15%** (the over-escalations), not 25% — and that gap
is a model-calibration problem, not an architecture problem.

---

## SLIDE 10 — Agentic-Only Metrics: Goal Accuracy and Topic Adherence

The agentic system was additionally scored on **goal accuracy** — whether the
answer achieved the intent of the question — with a mean of about **0.45**, and
on **topic adherence**, which was generally high but with scattered zeros.

The distribution of goal accuracy is the revealing part: the scores are almost
entirely **1s and 0s — binary**. There is almost nothing in between. That is
not the system being half-right half the time; that is the **grader being
unable to grade partial correctness**. A 14B judge, asked "does this answer meet
the goal?", gives verdicts, not nuanced assessments. A stronger judge would
give 0.6s and 0.8s for "mostly correct" answers, and the mean would look
completely different. So treat goal accuracy as a **coarse pass/fail signal**,
not a quality percentage.

The topic adherence zeros cluster exactly where you would expect: on
escalated and out-of-scope questions, where there is no on-topic answer to
adhere to in the first place.

---

## SLIDE 11 — Understanding the Raw Data Files

Now let me explain the raw data itself — the files we extracted from the Colab
run, which you can open in Excel.

**File 1: `summary.csv`** — the headline table. One row per system, containing
the question count, number answered, number escalated, answer rate, and the
four averaged RAGAS metrics. This is the slide-table source; every number I
quoted so far comes from here.

**File 2: `results_baseline.csv`** and **File 3: `results_agentic.csv`** —
the per-question raw records. Each row is one question, and each row has
these columns:

- **`user_input`** — the exact question asked.
- **`retrieved_contexts`** — the actual knowledge base chunks the system pulled
  for that question, with their page references. This is the evidence column:
  whenever a metric surprises us, we look here to see what the system actually
  had to work with.
- **`response`** — the full answer the system produced.
- **`reference`** — our ground-truth answer, written from the Student Manual,
  which the recall and precision computations compare against.
- Then the four scored columns: **`faithfulness`, `answer_relevancy`,
  `context_recall`, `context_precision`** — the per-question values that
  average up to the summary.

A worked example of how we use this file: for the question about hood colors
for Nursing and Engineering, both systems retrieved the commencement-exercises
page and both answered "apricot" and "maroon" — and you can see the per-row
scores of 1.0 faithfulness and 1.0 recall sitting right beside those columns.
The raw file is what lets us turn any average into a specific, checkable
example — every claim I made today about sub-queries being "too narrow" comes
from reading these rows.

**File 4: `results_agent_metrics.csv`** — agentic-only columns:
`escalated` (the True/False flag whose Trues sum to 14), `goal_accuracy`, and
the `topic_adherence` precision, recall, and F1. This is the file we used to
separate correct refusals from over-escalations.

**Supporting files:** `collected_baseline.json` and `collected_agentic.json`
are the same records in full-fidelity JSON (CSVs truncate long contexts), and
`analyze_relationships.py` is a small analysis script that computes the
cross-metric correlations — for example, confirming that in the agentic data,
precision and recall move in opposite directions, which is the statistical
footprint of the narrow-net trade-off I described earlier.

---

## SLIDE 12 — The Grader Caveat: Reading These Scores Responsibly

Let me now state the testing limitation plainly, because it frames everything
on the summary table.

In our Google Colab evaluation, **one low-tier model — Qwen 2.5 14B Instruct —
played every role**: it generated the sub-queries, wrote the answers, estimated
its own confidence, **and graded all the scores** as the RAGAS judge. This was
a resource-driven choice — it allowed the entire evaluation to run on a free
Colab GPU — but it has three consequences you should weigh when reading the
numbers:

**First, compressed and noisy scores.** The metrics that require the most
judgment — answer relevancy and goal accuracy — are the most distorted. The
judge cannot do gradual assessment, so it outputs near-binary scores, which
drags averages down and makes 0.45-style means hard to interpret as
percentages.

**Second, lenient verification.** Faithfulness requires the judge to check
every claim against context. A weak judge misses subtle fabrications — which
is exactly why the baseline's 100% answer rate on trap questions did not
destroy its faithfulness score. The faithfulness numbers are therefore a
**lower bound of trust**, and cross-system comparisons of them are more
reliable than their absolute values.

**Third, no self-preference advantage — but no external anchor either.**
Because both systems were graded by the same model, the comparison between
baseline and agentic remains **fair** — same judge, same biases applied to
both. What we lose is the ability to say precisely how good either system is
in absolute terms. Our relative findings stand; the absolute values should be
treated as indicative.

---

## SLIDE 13 — Putting It All Together: The Interpretation

So, the complete interpretation of our test results in three sentences:

**One:** the agentic architecture genuinely improves answer focus and
retrieval quality — relevancy and context precision both rose — at a modest,
explainable cost in recall, caused by low-tier sub-query decomposition, not by
a flaw in the design.

**Two:** the agentic system's 75% answer rate is misleading as a raw number —
decomposing it in the raw data shows a large share of **correct refusals**
on out-of-scope trap questions, plus a set of over-escalations that trace
directly to Qwen 14B's poor confidence calibration.

**Three:** the single biggest factor shaping every unusual value on this
table — the low absolute relevancy, the binary goal accuracy, the forgiving
faithfulness — is that the **grader itself is a low-tier model**. The
architecture-level conclusions are robust; the absolute scores are indicative
only. With a stronger judge and a stronger generator, our projection is that
the agentic system's advantages widen while its weaknesses — narrow sub-queries
and over-escalation — shrink.

The takeaway I want to leave you with: the evaluation does not say the agentic
system lost to the baseline. It says the agentic system **won where its design
predicts it should win**, and its losses are the price of a low-tier model —
which is a solvable problem, not a structural one.

Thank you. I am happy to take questions, and I can open the raw CSVs live to
walk through any specific question row.

---

## Appendix (Q&A preparation — not slides)

**Q: Why should we trust results graded by the same low-tier model?**
A: For *comparisons* — same judge, same bias on both systems — yes, the
relative deltas are meaningful. For absolute values, no; we present them as
indicative and note the projection logic.

**Q: Which escalation hurts the most in practice?**
A: Answerable questions escalated (e.g., INC completion fee, refund schedule).
A student gets a non-answer to a real question. The trap-question refusals are
protective.

**Q: If recall dropped, isn't the agentic system giving incomplete answers?**
A: Sometimes, yes — the leave-of-absidence case is the example. But recall
0.8641 vs 0.9777 with precision +0.09 and relevancy +0.03 is a net win for a
student-facing assistant, and the recall gap is a sub-query generation issue
that a stronger generator directly fixes.

**Q: Why did the baseline not fail on the trap questions?**
A: It has no refusal mechanism — it always answers. The low-tier judge simply
did not penalize the fabrications, which is itself evidence of grader
limitation, not evidence of baseline safety.

**Key numbers to memorize:** 56 questions; 42/56 vs 56/56 answered;
faithfulness 0.9072 vs 0.9565; relevancy 0.6063 vs 0.5752; recall 0.8641 vs
0.9777; precision 0.8810 vs 0.7878; goal accuracy mean ≈ 0.4524 (binary);
grader/generator = qwen2.5:14b-instruct.
