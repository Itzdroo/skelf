"""Attribution beside the score: what a wallet is, not only how it ranks.

The risk ranking answers "which wallet do I open first". It cannot answer "who
controls it", and that is the question a prospective customer said he would not
pay without. This module reads the label file the tool already ships as its
exchange registry and puts the answer next to every wallet the page lists.

Three rules the wording follows:

* a label says what a public source published, so the sentence carries the
  source and the date it was read rather than stating it as a fact about today;
* a venue is not a suspect, so a labelled exchange wallet is described as where
  value stopped rather than as a wallet under suspicion;
* no label is better than a guessed one, so an address the file does not name
  carries no entity at all and the page says nothing about it.
"""

from __future__ import annotations

from app.models.schemas import ExitHop, MlRiskAssessment, RankedDispersalCandidate, WalletEntity
from app.services.complaint import EntityLabel, ExchangeRegistry

#: How a kind reads on a page. The score says how a wallet ranks; this says what
#: the wallet is, in the fewest words that stay true.
KIND_WORDS = {
    "exchange": "exchange wallet",
    "custodian": "custodian wallet",
    "mixer": "mixer",
    "bridge": "bridge contract",
    "sanctioned": "sanctioned address",
    "scam": "reported scam address",
}

#: Kinds where a high score is a fact about the flow, not about the operator.
INFRASTRUCTURE_KINDS = {"exchange", "custodian", "bridge"}


def wallet_entity(registry: ExchangeRegistry | None, chain: str, address: str) -> WalletEntity | None:
    """The label for one address, or None when no source in the file names it."""

    if registry is None or not address:
        return None
    label: EntityLabel | None = registry.label_for(chain, address)
    if label is None:
        return None
    return WalletEntity(
        name=label.entity,
        kind=label.kind if label.kind in KIND_WORDS else "exchange",
        label=label.label,
        source_url=label.source_url,
        retrieved_at=label.retrieved_at,
        note=label.note,
    )


def entity_phrase(entity: WalletEntity) -> str:
    """One sentence fragment naming the entity, its kind, its source and its date."""

    words = KIND_WORDS.get(entity.kind, entity.kind)
    read = f", read {entity.retrieved_at}" if entity.retrieved_at else ""
    return f"{entity.name}, a {words} ('{entity.label}'{read})"


def annotate_assessment(assessment: MlRiskAssessment, registry: ExchangeRegistry | None, chain: str) -> None:
    """Label the exit hop and every wallet the assessment lists, in place."""

    if registry is None:
        return
    if assessment.exit_hop is not None:
        _label_hop(assessment.exit_hop, registry, chain)
    for row in assessment.ranking:
        row.entity = wallet_entity(registry, chain, row.address)
    for recipient in assessment.recipients:
        recipient.entity = wallet_entity(registry, chain, recipient.address)
    for row in assessment.structural_order:
        row.entity = wallet_entity(registry, chain, row.address)


def _label_hop(hop: ExitHop, registry: ExchangeRegistry, chain: str) -> None:
    hop.entity = wallet_entity(registry, chain, hop.address)


def annotate_candidates(
    candidates: list[RankedDispersalCandidate], registry: ExchangeRegistry | None, chain: str
) -> None:
    """Label the value-ordered dispersal list as well as the risk ranking."""

    if registry is None:
        return
    for candidate in candidates:
        candidate.entity = wallet_entity(registry, chain, candidate.address)


def annotate_graph(graph, registry: ExchangeRegistry | None, chain: str) -> None:
    """Label graph nodes, so the drawn graph names a wallet the same way."""

    if registry is None or graph is None:
        return
    for node_id, data in graph.nodes(data=True):
        if data.get("kind") == "transaction":
            continue
        entity = wallet_entity(registry, chain, str(node_id))
        if entity is not None:
            data["entity"] = entity


def attribution_highlights(assessment: MlRiskAssessment | None, registry: ExchangeRegistry | None, chain: str) -> list[str]:
    """Sentences for the report when a wallet in it is a named entity.

    Only facts a reader would otherwise misread are worth a line: where the
    value stopped, and whether a wallet at the top of a list is a sanctioned
    address rather than an anonymous suspect.
    """

    if assessment is None or registry is None:
        return []
    lines: list[str] = []
    hop = assessment.exit_hop
    if hop is not None and hop.entity is not None:
        if hop.entity.kind in INFRASTRUCTURE_KINDS:
            lines.append(
                f"The exit hop {hop.address} is {entity_phrase(hop.entity)}. The value stopped at that "
                "wallet's operator rather than at a suspect, so a freeze request goes to them and the "
                "wallets downstream of it are worth reading only if value moved on again."
            )
        else:
            lines.append(
                f"The exit hop {hop.address} is {entity_phrase(hop.entity)}. That is a statement about "
                "the address, not a finding about who moved the funds, and the source it came from can be "
                "re-read at the URL on the page."
            )
    sanctioned = [row for row in assessment.ranking if row.entity is not None and row.entity.kind == "sanctioned"]
    if sanctioned:
        names = sorted({row.entity.name for row in sanctioned if row.entity is not None})
        lines.append(
            f"{len(sanctioned)} ranked wallet(s) sit on a sanctions list: {', '.join(names[:3])}"
            f"{' and others' if len(names) > 3 else ''}. A sanctions listing is an order, not a court "
            "finding, and it can be amended or removed, so re-read the source before relying on it."
        )
    return lines
