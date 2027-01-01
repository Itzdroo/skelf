# Labelled case corpus

Real incidents, one entry per case, used to score the tracer against cases whose
outcome is known rather than against one hand-picked success.

Every entry answers the same four questions, and every answer is sourced:

- `start`: the address a complaint would start from - the victim, the pool, the
  drained wallet. Not the attacker's address and not their contract, because a
  complainant does not have those.
- `window`: the block window the incident happened in.
- `reached`: the wallets the money is known to have reached, as published.
- `source`: where those labels come from, with a URL. Labels are taken from
  published post-mortems, exploit reproductions and investigator reports. An
  entry with no source is not a label, it is our assumption, and it does not
  belong here.

Scoring runs the tracer from `start` and asks how many of `reached` it finds on
its own. It says nothing about whether a graph is readable; that is a person's
judgement, and it stays with a person.

Run it with:

    python scripts/score_corpus.py --corpus corpus/cases.json

Add a case whenever the exploit watch handles one. The point of a set is that a
change that helps one case and breaks another shows up as a change in the totals
rather than as a claim.
