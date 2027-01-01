# What the corpus can and cannot train

A miss is a wallet the money is known to have reached and the tracer did not draw.
The scorer records one per miss with the run's own reason: a contract the walk
refused, an address budget that ran out, a provider that refused a read, a window
that came back empty.

That is a label for the **tracer**. It says the graph is missing an edge. It does
not say a wallet is criminal, and it must not be used as if it did: the risk model
scores a wallet on its transfer behaviour, and training it on reachability would
teach it to score wallets by how far the tracer happened to walk.

## The numbers

`scripts/train_from_corpus.py` refuses to fit anything below:

- 30 incidents
- 300 labelled wallets
- 60 recorded misses

Why: the shipped model is logistic with ten features, and a coefficient per
feature wants tens of examples per feature before it means anything. Wallets
inside one incident are correlated - same window, same token, often the same
counterparty - so the effective sample size is closer to the number of incidents
than to the number of wallets. The miss floor keeps the tracer's own errors
represented instead of drowned by the cases it already gets right.

As of 31 Dec the corpus holds one incident and one labelled wallet, so the
shortfall is 29 incidents, 299 wallets and 60 misses. The script says that and
exits non-zero rather than fitting a model to it.

## In the meantime

- The shipped model does not change. Every miss is a regression test against the
  corpus, not a training example.
- Each incident the exploit watch handles adds one entry: the start address, the
  window, the wallets the money reached, and the published source that says so.
- The first thing worth training is not the risk model at all. It is the tracer's
  reachability, measured as the corpus score before and after a change - which is
  what `scripts/score_corpus.py` already does, per case, with the same labels.
