# Risk model card

Model `cupel-ml-risk` version **0.2.0**, feature schema `cupel.ml.v2`,
trained 2026-12-15. The artifact that ships is `risk_model.json`; every version is kept
under `models/` with its metrics in `models/manifest.json`.

The artifact ships with `provisional: true`. Its false-positive measurement is reported under
**False positives on the active end** below, re-taken on the shipped build on 30 December 2026 on full
histories: 177 ordinary wallets from the frozen set, none of them used in training, 7.3% of them in the
high band. That is worse than the 16 December probe it replaces (127 wallets, 0.12, 2.4%), and it is
the figure this card stands behind. What keeps the word provisional is a precision figure measured on a
sample missing its hardest cases, the busiest ordinary wallets, and the fact that below about twenty
transfers a wallet's score rests on a handful of rows. The flag travels inside the artifact so a
rebuild cannot quietly drop the word, and `tests/test_model_artifact.py` reads this card's weight
table, intercept, training counts and sample sizes against the artifact, so the two cannot drift apart
again.

## What it does

Ranks the wallets a case already traced, so an investigator reads the likeliest
intermediaries first instead of working through every address in the graph. It is a
ranking and triage aid attached to one case; it is not an accusation, and it does not
see any chain data the rule engine has not already fetched.

## How the score is built

A logistic model over standardised wallet behaviour. The score is the intercept plus one
term per feature, so every score can be decomposed exactly into the features that
produced it (the API returns the top drivers per wallet).

| Feature | Weight |
| --- | --- |
| unique counterparties (`counterparty_breadth`) | +3.433 |
| share of transfers inside one short window (`burst_ratio`) | +1.088 |
| value kept versus value moved (`value_retention`) | +1.054 |
| same-block in and out (`same_block_ratio`) | +0.731 |
| number of transfers (`activity_volume`) | -1.113 |
| distinct tokens moved (`token_breadth`) | -1.927 |

Intercept +0.219. Every feature is standardised on the training set before it is weighted, so a
weight is a change in the log-odds per standard deviation of that feature, not per token or per
transfer. The exact figures are in `risk_model.json`: `intercept` and the `weight` of each entry
under `features`.

Seven features carry weight 0 because the selection step rejected them: `out_in_ratio`, `max_fanout`,
`one_off_counterparty_ratio`, `active_span`, `top_recipient_share`, `roundtrip_ratio` and
`sender_only_share`. They are kept in the artifact only so the vector stays aligned with the app, and
a driver list that showed one of them would be describing a model that does not ship.

What drives a rank, in the artifact that ships: a wallet rises on breadth - many counterparties, value
kept rather than passed on, transfers bunched into one short window, and value in and out inside a
single block. Two weights pull the other way and are just as load-bearing: more transfers lowers the
score, and moving many distinct tokens lowers it further. Those two are why a busy ordinary wallet
does not rank on activity alone.

## What it was trained on

147 wallets from the ScamSniffer public scam/phishing address blacklist against 135 ordinary externally owned wallets sampled from Ethereum blocks inside those scam wallets' own active periods, with public transfer histories read from the Blockscout API.

- 147 scam/phishing wallets (ScamSniffer public blacklist, sampled with a fixed seed)
- 135 ordinary externally owned wallets, era-matched: each one taken from
  a block inside a sampled scam wallet's own active period, excluding contracts, named entities
  and anything on a known list.
- Every feature is rebuilt from the wallet's public ERC-20 transfer history (Blockscout API), so
  anyone can rerun the pipeline.

## Held-out evaluation - first version that survives an activity control

The holdout is split before any feature or hyper-parameter choice and scored once.

**How the negative class was rebuilt.** The first attempt sampled ordinary wallets from block
transactions, which are wallets caught transacting: nearly all of them ran past the fetch page cap
and the model learned activity level instead of behaviour. Ordinary wallets are now sampled from
token holder lists, away from the exchange-heavy top of each list, and any history that runs past
the page cap is dropped from **both** classes. That gives 147 scam wallets and 162 ordinary wallets,
matched down to 135 so their activity spread matches the scam class.

| Metric | Holdout, Ethereum (84 wallets: 44 scam, 40 ordinary) |
| --- | --- |
| ROC AUC | 0.872 |
| PR AUC | 0.904 |
| Precision at 25 | 0.920 |
| Recall at 1% FPR | 0.432 |
| Recall at 5% FPR | 0.591 |
| Brier | 0.140 |

**Every number in that table is an upper bound, not an estimate.** They were measured on wallets whose
transfer history fit inside the fetch page cap. A wallet busier than the cap was dropped from both
classes, and in this sample that removed the busiest ordinary wallets: 51 of the 177 ordinary wallets
in the evaluation population. Busy wallets are what the activity features rank highest, so restoring
them can only add high-scoring non-scam wallets to the top of the ranking. Three of them inside the top
25 would take precision at 25 from 0.920 to 0.80. The ROC AUC, PR AUC, recall at fixed FPR and Brier
figures carry the same bias for the same reason, and none of them should be quoted without this
paragraph.

**Two different 0.92s, which agree by coincidence.** The 0.920 precision at 25 above is this holdout:
84 wallets, 44 scam and 40 ordinary, from the training build. The frozen evaluation set in
`app/data/ml/frozen_set.json` also reported precision at 25 of 0.92, on 284 wallets after its own
censoring; on full histories, which is what the section below measures, the same ranking gives 0.72. They are separate measurements on separate samples. The frozen set's number is the one that
moves only when the model or the data source changes, and its excluded rows carry the same caveat
described above.

**What was and was not verified on 20 December 2026.** Three facts, and none of them is that the
figures above were measured end to end that day. Re-scoring the stored features reproduces 0.8796 ROC
AUC and 0.92 at 25 exactly, so the figures are what the stored set produces. The shipped chain read
Blockscout on 40 of 40 wallets tried and never consulted the fallback provider while Blockscout was
answering, so Blockscout-first is the path a healthy deployment takes. And a fresh fetch cannot
reproduce the same sample, because transfer histories move: on that 40-wallet check the same wallets
scored 0.7578 AUC from stored features against 0.7826 from fresh rows, with 38 of the 40 answering both
times. Forty wallets is too few to read a direction into that gap, and it should not be taken as
evidence that fresh rows score better. Reproduction is a property of the stored features, not of the
chain.

**The same question on all 284 rows, 27 December 2026.** The 40-wallet check above is too small to read a
direction from, so it was repeated on the whole set. Every uncensored row was re-read through Routescan,
the keyless second provider, and scored with the deployed artifact. Two hundred and sixty-five of the 284
came back within 0.2 of their stored score, 153 of them to the exact same number, so the two providers
agree on most wallets. Nineteen did not: 17 are scam-labelled, and 17 of the 19 scored lower. Those 19
carry the whole difference. Stored, the sample reads 0.8796 ROC AUC; fresh, 0.8547. Drop the 19 and the
same rows read 0.8813 against 0.8816. Depth is not the cause: on the 147 rows read at both two and four
pages the AUC moved by +0.0004 (bootstrap interval 0.0000 to +0.0016), and the nine wallets that moved by
more than 0.2 scored identically to three decimals at either depth. So the gap between the stored set and
a fresh read is a disagreement between providers on about one wallet in fifteen, not a decline in the
sample and not a truncation artefact. Which provider is right on those 19 is unresolved: Blockscout, the
source the stored features came from, refused every request from the measuring host, so they could not be
re-read on the provider that produced them.

**The 19 are small wallets, and that is the whole of it.** Stratifying the same 284 rows by how many
transfers the stored features were built on puts every mover in the thin tail: rows with 0 to 5 transfers
(124 of them) moved by 0.069 on average and 13 crossed 0.2; rows with 6 to 20 (90) moved by 0.044 and 5
crossed; rows with 21 to 100 (70) moved by 0.013 and 1 crossed. Above 20 transfers the two providers read
0.8116 stored against 0.8152 fresh, a difference of +0.0036, which is noise at that sample size. No row in the set has
more than 100 transfers, because the fetch stops at two pages of 50, so the largest wallets are not in this
comparison at all.

The reason is arithmetic rather than provider quality. On a wallet with three transfers, features like
one-off counterparty share, top recipient share and value retention are ratios over one or two rows, so a
single transfer that one provider lists and another does not moves nearly every feature at once. The
largest drop in the set is a wallet whose stored features imply three counterparties and two tokens, where
Routescan returns one transfer and an independent third source, Ethplorer, returns two. Nothing about that
wallet's score was stable enough to defend, and no provider swap was needed to produce the swing: a
different page of the same history would have done it.

That is worth saying plainly because it is a limit of the score, not of the re-read: below about twenty
transfers a wallet's position rests on a handful of rows.

**So every ranked wallet now says what its score rests on, 28 December 2026.** Each row in the ranking
carries the number of transfers its features were built on, and the exported case file carries it in a
column of its own. Below twenty transfers the row also carries one sentence: "This score rests on 3
transfers, so it is less stable than one built on a fuller history." The threshold is a disclosure line
and nothing else: no score is withheld, suppressed or moved by it, and the ranking order is exactly what
the artifact produces. Twenty is where the re-read above stops moving wallets, which makes it a measured
line rather than a round number.

**Three ways this measurement was flattering itself, all found after the fact.** The evaluation sample
excluded the busiest wallets, and the excluded rows were 51 ordinary against 7 scam, so the precision it
reported was an upper bound rather than an estimate. The read path scored a refused read as a wallet
with no activity, so a wallet nobody could see was scored as a quiet one, which for a risk model is a
false negative with a clean conscience. And a trail count on a report came from the drawing rather than
from the data. None of the three was visible in the number itself: each was found by asking what the
number was made of. The correction in each case was to make the ingredient visible rather than to change
the arithmetic.

**What "censored" means here, and what it does not.** A row is marked censored when its history was
not read to the cap. Two different things produce that and the flag does not say which: the wallet had
more transfers than the cap allowed, or the endpoint refused the read. The first is a wallet we know is
active and cannot see; the second is a wallet we know nothing about. They bias in opposite directions,
so a number computed with these rows excluded should say "not read to the cap" rather than "too busy to
read", and where the reason is unknown it should say that rather than pick one. The public endpoint
does refuse reads: on 20 December 2026 its transfer endpoint answered HTTP 500 for almost every
address tried, including the USDT contract, while its other endpoints answered normally, so a failed
read is a live condition and not a hypothetical.

**Most censored rows are busy, not refused.** A re-read of every wallet in the set on the morning of
20 December 2026 answered for 53 of its 58 censored rows and 264 of its 284 uncensored ones. So
"censored" here mostly means the wallet had more transfers than the cap rather than that the endpoint
refused it, and 53 of 58 is the number behind "not read to the cap". The 20 uncensored rows that failed
that morning are a different case, and the set itself says they were readable: a row whose read had
failed when the set was built would carry a zero history, and all 20 carry real activity with the same
spread as the wallets that answered (median activity volume 2.01 against 1.84, active span 12.0 against
14.8, counterparty breadth 1.61 against 1.61). Those reads had succeeded when the set was built on
19 December, so that morning's failures were the endpoint and not the addresses. Re-read twice more
over the following two hours, all 20 answered in at least two of the three rounds and 58 of 60
attempts came back complete; the two that did not were single requests that failed while another
request in the same round succeeded. Across the same 90 single-page reads, six came back HTTP 500
while the endpoint was up and neighbouring reads were succeeding, about one in fifteen, which is
close to the 7 per cent of the frozen set that came back read_error that morning. The fetch asks once
more when a read is refused, two seconds later, which converts 79 per cent of the refusals it meets
against 64 per cent at a four-hundred-millisecond wait; that is a recovery rate and not a coverage
claim, since how many wallets stay unreadable follows how hard the endpoint is refusing rather than
how long the retry waited.

**A decoding correction, and why the numbers above did not move.** The history mapper that reads a
second provider treated a token that did not state its decimal count as having zero decimals, and an
amount at zero decimals is a trillion times the real one. The value features sum amounts, so one such
row was not a small error in a wallet's ratio, it was a different number wearing the same name. The
mapper now takes the ERC-20 default of eighteen and marks those rows, so a dump says which rows leaned
on the assumption rather than hiding it. This affects only rows decoded from that provider: the shipped
path reads Blockscout, whose rows always carry decimals, so nothing published here moved. Re-scored on
the shipped provider after the fix, the frozen set returns the same figures to four places, 0.8796 ROC
AUC and 0.92 at 25 on the 284 uncensored rows, 0.8679 and 0.84 at 25 on all 342.

Cross-validated ROC AUC on the training half while choosing features and L2: 0.944.
Bands: **high** at score >= 0.948, **medium** at score >= 0.856.

**The activity control is the point.** `scripts/ml/diagnose.py` scores the transfer count on its own
at 0.455 ROC AUC on the same holdout, and the model inside four activity bands averages 0.868
(0.795 / 0.848 / 0.929 / 0.900). So the separation is not activity level wearing a different name,
which is what the two earlier versions were.

**What is still wrong with it.** The negative class is one population: wallets that hold a token. The
strongest feature is value retained versus value moved, and a legitimate wallet that moves value
straight through - a trader, a payment processor, a bridge user - could look like a scam wallet to
this model. That was a suspicion until it was measured, and the measurement is reassuring but not
proof.

**False positives on the active end, measured on 16 December 2026.** The wallets dropped from training
for running past the fetch cap are the busiest ordinary wallets in the sample, which is exactly the
population most at risk of being flagged. Scored as a probe (127 wallets, none of them in training),
they average 0.12 and only 2.4% land in the high band, against 2.5% for the holdout's ordinary wallets
and 43% for known scam wallets. Activity alone is not what pushes a wallet up the ranking.

**Re-taken on the shipped build, 30 December 2026.** The probe above describes the 16 December build,
and the frozen set and the read path both changed after it. Re-run against the artifact that ships, on
the frozen set's own ordinary wallets - 126 rows not cut at the page cap, none of them used in training
- the same statistic is worse than the probe suggested: 7.3% land in the high band against 49.7% of the
set's scam wallets. The 51 censored ordinary rows, whose
history was cut at the cap, average 0.31 with 3.9% in the high band; they are excluded from the figure
above for the same reason they are excluded everywhere else in this card.

That is a false-positive rate about two and a half times the one the earlier probe reported, on the
population this model is most likely to flag by mistake, so the earlier number should not be quoted.
`scripts/ml/frozen_eval.py` prints the same figures on the rows it has, and
`tests/test_model_card_false_positive.py` holds this card to them and to the full-history rows, so the card
cannot drift from the artifact again.

**The full-history re-read, 30 December 2026: the rate was 5.6% and it is 7.3%.** The frozen set was
built with a 100-transfer cap, and 51 of its 177 ordinary wallets ran past it and were dropped - the
busiest ones, which are the wallets most likely to be flagged by mistake. That made the published rate a
measurement of the easy half. Every one of the 58 censored rows (51 ordinary, 7 scam) was re-read past the
cap through Routescan, at up to a thousand transfers; the median wallet in that group turned out to have
712. Features were rebuilt with the app's own builder and scored with the shipped artifact. On the
censored rows the ordinary high-band share goes from 3.9% to 11.8%, and on the whole set the honest figure
is 7.3% of 177 ordinary wallets in the high band against 49.7% of 165 scam wallets. The published number
was flattering itself, and this is the number that replaces it. `app/data/ml/frozen_full_history.json`
holds the re-read rows so the figure can be recomputed rather than trusted.

The re-read reads the censored rows through Routescan while the uncensored rows keep their stored
Blockscout features, so the measurement mixes two providers. On busy histories that costs little - the
provider comparison above puts agreement above twenty transfers within 0.004 AUC - and every wallet in
this group has hundreds.

**The ranking, in the units the product is used in, 30 December 2026.** The band numbers answer whether a
wallet crossed a line. The tool's job is an order, so the same 342 rows on full histories were ranked by
the shipped artifact and read at the top, where an investigator actually reads:

| Metric | Value | Bootstrap 5-95% over rows |
| --- | --- | --- |
| precision@1 / @3 / @5 / @10 | 0.0 / 0.0 / 0.2 / 0.4 | @5: 0.0 to 0.6 |
| recall@1 / @3 / @5 / @10 | 0.0 / 0.0 / 0.6% / 2.4% | @10: 0.6% to 4.8% |
| where a scam wallet lands | median rank 97 of 342 (28.4% down) | - |
| scam wallets in the top 10 / 25 / 50 | 4 / 18 / 42 of 165 | - |

Read plainly: the very top of the list is where the model is weakest, not strongest. The first ten rows
hold four scam wallets against a base rate of 48% in this population, so precision@10 is *below* what
picking at random would give; the ordinary wallets that look scam-like are exactly the ones that score
highest. The advantage starts around rank ten and is clear by rank twenty-five, where precision is 0.72,
and the ranking does concentrate - 42 of 165 scam wallets in the top 50 of 342. Read the first fifty, and
treat the top five as unverified.

Two cautions belong with those numbers. This population is 48% scam, far more scam-heavy than a real case,
so precision at a fixed k here is optimistic for a case that traces mostly ordinary wallets. And
precision@k depends on how long the list is, which is why the rank share is reported beside it.

The earlier precision@25 of 0.92 was measured on the censored sample, 284 rows. On full histories it is
0.72 on the same kind of ranking, and 0.72 is the figure that belongs to this card.

**The high band moved on 30 December 2026, from 0.947746 to 0.955.** The old boundary was set from the
training holdout's distribution. The two boundaries were compared on the same rows, with nothing else
changed: on full histories 0.947746 flags 14 of 177 ordinary wallets and catches 82 of 165 scam wallets;
0.955 flags 13 and catches the same 82. Exactly one wallet sits between the two boundaries and it is
ordinary, so the move costs no detection. It is a small step and it is the last free one: on the same
rows 0.96 loses 7 of the 82 and 0.99 loses 35.

The external-validation and scoring-view tables below were measured at the previous boundary, 0.947746,
and their high-band shares have not been re-taken at 0.955.

What the probe does not cover: a wallet that passes value through in a handful of large transfers - a
payment processor, a bridge, an OTC desk - has a different shape from a busy retail trader, and nothing
in this sample measures it. The score ranks wallets for a human to look at; it does not decide
anything.

**Still thin.** The external test below is evidence that the behaviour carries to Ethereum wallets the
model has not seen, rather than confirmation, and 40 ordinary wallets in a holdout is a small sample.

## External validation: two sources the model never saw

`scripts/ml/evaluate.py` scores the shipped artifact on label sets that were never in training and
that were produced by other processes entirely. This is the test a claim has to survive, because a
model can separate its own holdout and still know nothing transferable.

| Set | Wallets | Mean score | Share in high band | Share in medium band |
| --- | --- | --- | --- | --- |
| Holdout scam wallets | 44 | 0.753 | 0.432 | 0.591 |
| Holdout ordinary wallets | 40 | 0.253 | 0.025 | 0.050 |
| Etherscan "Hack Alert" tags | 78 | 0.772 | 0.282 | 0.500 |
| OFAC sanctioned addresses | 61 | 0.576 | 0.230 | 0.344 |

Read against the ordinary-wallet column, the model puts Etherscan's hack-tagged wallets in its high
band about eleven times as often as it puts ordinary wallets there, and OFAC-sanctioned addresses
about nine times as often. Neither list was used in training, and sanctions are labelled by a
government process rather than by a scam detector, so the behaviour it learned is not specific to one
provider's definition of a scam.

The two external sets score below the model's own scam class (0.28 and 0.23 against 0.43). That is
what transfer looks like: the lists overlap but are not the same thing, and Etherscan does not say
whether a hack-tagged address is the attacker, an intermediary or a loss address. A model that scored
them as high as its training positives would be suspicious, not impressive.

## Why a logistic model ships when the trees score higher

`scripts/ml/compare_models.py` fits the same rows with the same split and reports the alternatives.
Holdout of 84 wallets:

| Model | ROC AUC | PR AUC | Precision at 25 | Per-wallet explanation |
| --- | --- | --- | --- | --- |
| Logistic (shipped) | 0.872 | 0.905 | 0.920 | exact: intercept plus one term per feature |
| LightGBM, depth 2 | 0.921 | 0.927 | 0.960 | SHAP additive, exact for the trees |
| LightGBM, depth 3 | 0.923 | 0.928 | 0.960 | SHAP additive, exact for the trees |
| Random forest | 0.910 | 0.913 | 0.920 | feature importances only, nothing per wallet |

The boosted trees are ahead by about 0.05 ROC AUC, which on a holdout of 84 wallets is a couple of
wallets either way, not a settled difference. The shipped model stays logistic for one reason: an
investigator has to defend a flag, and "the intercept plus one term per feature" is a sentence
someone can say in a charge sheet, while "SHAP values from a 200-tree ensemble" is not.

If the gap holds when the sample is several times larger, the honest move is to revisit it with SHAP
values and a written explanation of what a SHAP contribution means to a non-specialist. That decision
belongs to Dhruv, not to a pipeline default.

## What this number does not say

- **The negative class is assumed benign, not verified.** An ordinary wallet sampled from a
  block is only "not on any list we hold". Some of them will be unreported scam wallets, which
  makes the measured separation pessimistic rather than optimistic, but it is not a clean label.
- **The sample is small.** 282 wallets, 84 of them held out. A confidence
  interval on a holdout of that size is wide; treat differences smaller than a few points as noise.
- **Class balance is artificial.** The model was fitted on roughly one scam wallet per ordinary
  wallet. Real cases are overwhelmingly ordinary wallets, so the raw score overstates risk.
  Read it as relative risk and use the bands, which are set from the holdout distribution.
- **The training view is a wallet's own history; a case is a short window.** Features are ratios
  and log counts, which keeps them comparable, but a five-block case window is not a 100-transfer
  history. Before these scores are used to compare wallets across cases, the features need
  recomputing inside a short block window and the ranking re-checked there.
- **No Skelf case has ever been used for training.** There are no solved cases yet. When there
  are, they get a separate evaluation, not a silent retrain.

## Retraining

```bash
python scripts/ml/sources.py                       # refresh the public label lists
python scripts/ml/dataset.py --stage positives
python scripts/ml/dataset.py --stage negatives
python scripts/ml/train.py                         # writes the artifact, manifest and this card
```

## Widening the scoring view: what it buys, measured

Production clamps every analysis to `MAX_BLOCK_RANGE` blocks (5 by default), so the model has been
scoring a five-block slice of each wallet a case traces. The shipped artifact scored at several slice
widths, on identical wallets and an identical holdout (147 wallets, 69 scam), only the width changing:

| Scoring view | ROC AUC | PR AUC | scam in high band | ordinary in high band |
| --- | --- | --- | --- | --- |
| 5 blocks (deployed default) | 0.5543 | 0.5755 | 42.0% | 17.9% |
| 20 blocks | 0.6661 | 0.6784 | 36.2% | 12.8% |
| 100 blocks | 0.7755 | 0.7760 | 36.2% | 3.8% |
| 30,000 blocks | 0.9014 | 0.8399 | 39.1% | 3.8% |
| widened history (2 pages) | 0.9469 | 0.9217 | 44.9% | 1.3% |

At the deployed cap the ranking is barely better than chance, the high band fires on 17.9% of ordinary
wallets, and more than half of scam wallets never reach it. At the widened view the same artifact ranks
at 0.947 and the high band fires on 1.3% of ordinary wallets. The recovery is monotone in the width,
which is why this is a serving change rather than a model change: the artifact was never the problem,
the slice it was shown was.

**How the window was constructed.** There are no Skelf cases with labelled outcomes, so the window here
is synthetic: the busiest contiguous slice of a wallet's own history at the chosen width. That is the
most favourable slice a real case could show, so the five-block figure is an upper bound on deployed
performance rather than an estimate of it. A real trace's `from_block` is chosen by the user, usually
the incident window, and has no reason to land on a wallet's busiest moment.

**What these rows are not.** They were measured by rebuilding features offline from fetched
histories, not by running the engine on a case, so they describe the artifact at several scoring widths
rather than the deployed path. The deployed path scores differently: before 19 December it merged the
case window with the fetched history without deduplicating, so every transfer in both was counted twice
and widened scores were depressed by an amount that grew the more of a wallet's history the case window
covered. That is fixed, but no end-to-end measurement of the deployed path exists yet, and until one
does these numbers should not be quoted as what a deployed case scores.

**Limits on the numbers.** Fetches cap at two pages, so the 30,000-block row holds a median of 19
transfers; a real 30,000-block trace sees more events and its features would not be identical, so that
row is directional. The widened column means "the wallet's whole fetched history", not its whole life,
for the same reason. All rows were scored with the shipped v0.2.0 artifact; the retrained artifacts and
their own comparison live on the research branches.

**What it costs.** Widening runs only for wallets that can appear in the ranking, up to `ML_HISTORY_PAGES`
pages each (default 2), and everything fetched is cached for 24 hours, so a second trace of the same case
costs nothing. On Ethereum the fetch is Blockscout, which needs no key but is rate-limited, which is why
the depth is a setting. Setting `ML_HISTORY_PAGES=0` turns widening off and returns the model to
case-window scoring, which the table above says is close to chance.
