from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path

from app.core.chains import get_chain_config
from app.models.schemas import (
    AnalysisProfile,
    ComplaintPackage,
    ExchangeTouchpoint,
    FreezeRequestDraft,
    SankeyPayload,
    TimelineEntry,
)


logger = logging.getLogger(__name__)

EXCHANGE_ROLE_TAGS = {"exchange_candidate"}

TIMELINE_LIMIT = 25
EVIDENCE_TX_LIMIT = 10


#: The kinds of entity the label file may name. An exchange is infrastructure a
#: case can stop at; a mixer, a bridge and a scam or sanctioned address are
#: things an investigator has to read as what they are rather than as a score.
ENTITY_KINDS = ("exchange", "custodian", "mixer", "bridge", "sanctioned", "scam")


@dataclass(frozen=True)
class EntityLabel:
    """What one address is, who says so, and when it was read.

    Every label carries its own source URL and the date it was read, because an
    exchange rotates hot wallets and a sanctions list changes: a label without a
    date invites a reader to treat yesterday's fact as today's.
    """

    entity: str
    kind: str
    chain: str
    label: str
    source_url: str
    retrieved_at: str
    note: str | None = None


class ExchangeRegistry:
    """Labelled wallet addresses by entity, loaded from a JSON file.

    File schema: {"entities": [{"name": str, "kind": str, "chain": str,
    "addresses": [str], "labels": {address: str}, "source_url": str,
    "retrieved_at": "YYYY-MM-DD"}]}. The file began as an exchange registry and
    keeps that name and this class name, so existing references and deployments
    keep working; it now also carries mixers, bridges, sanctioned addresses and
    known scam clusters, and only the exchange entries are used to decide where
    the exit hop stops.

    Investigators add or correct entries as they confirm them; an address that
    is not in the file is simply unknown, never "not an exchange".
    """

    def __init__(self, path: Path | None) -> None:
        self._names: dict[tuple[str, str], str] = {}
        # The address as the file writes it, so a letter can print a TRON
        # address in its own case rather than the lowercased key.
        self._display: dict[tuple[str, str], str] = {}
        self._labels: dict[tuple[str, str], str] = {}
        self._entities: dict[tuple[str, str], EntityLabel] = {}
        self._as_of: str | None = None
        if path is None or not path.exists():
            return
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("exchange_registry_unreadable", extra={"error": str(exc)})
            return
        self._as_of = str(data.get("as_of") or "").strip() or None
        # "exchanges" is the older key, still read so a deployment pointing at an
        # older file keeps its labels instead of silently losing them.
        for entry in data.get("entities") or data.get("exchanges") or []:
            name = str(entry.get("name", "")).strip()
            chain = str(entry.get("chain", "ethereum")).strip().lower()
            if not name:
                continue
            kind = str(entry.get("kind") or "exchange").strip().lower()
            retrieved_at = str(entry.get("retrieved_at") or entry.get("as_of") or "").strip()
            source_url = str(entry.get("source_url") or "").strip()
            note = str(entry.get("note") or "").strip() or None
            labels = entry.get("labels") or {}
            for address in entry.get("addresses", []):
                key = (chain, str(address).lower())
                # The words the source used for this address. A hand-written
                # entry that only names the entity still labels the address, and
                # the name is the only wording it gave, so it is what gets stored.
                label = str(labels.get(str(address)) or labels.get(str(address).lower()) or name).strip()
                if not label:
                    continue
                self._names[key] = name
                self._display.setdefault(key, str(address))
                self._labels[key] = label
                self._entities[key] = EntityLabel(
                    entity=name,
                    kind=kind,
                    chain=chain,
                    label=label,
                    # A file that records one URL for a whole entry writes the
                    # address into it, so each address still resolves to its own
                    # page rather than to the entry's first address.
                    source_url=source_url.replace("<address>", str(address)),
                    retrieved_at=retrieved_at,
                    note=note,
                )

    @property
    def as_of(self) -> str | None:
        """The date the file says its addresses were read."""
        return self._as_of

    def name_for(self, chain: str, address: str) -> str | None:
        return self._names.get((chain.lower(), address.lower()))

    def label_for(self, chain: str, address: str) -> EntityLabel | None:
        """What this address is, or None when no source in the file names it."""
        return self._entities.get((chain.lower(), address.lower()))

    def listing(self, chain: str | None = None) -> list[dict[str, str]]:
        """Every labelled address, so the page can name what a trace touched.

        Read-only and already public: each address is a tag or a listing a public
        source published. The browser needs the name to address a freeze request
        to the right compliance team instead of to "an exchange", and the date
        so a reader can tell a fresh label from a stale one.
        """
        wanted = chain.strip().lower() if chain else None
        entries: list[dict[str, str]] = []
        for key, name in sorted(self._names.items(), key=lambda item: (item[1].lower(), item[0][1])):
            entry_chain, address = key
            if wanted and entry_chain != wanted:
                continue
            entity = self._entities.get(key)
            entries.append(
                {
                    "address": self._display.get(key, address),
                    "name": name,
                    "chain": entry_chain,
                    "label": self._labels.get(key, ""),
                    "kind": entity.kind if entity else "exchange",
                    "source_url": entity.source_url if entity else "",
                    "retrieved_at": entity.retrieved_at if entity else "",
                }
            )
        return entries

    def addresses(self, chain: str, kind: str = "exchange") -> frozenset[str]:
        """Every known wallet of one kind on a chain, lowercased.

        The default is the exchange set, because that is the set the exit hop
        stops at and the risk model excludes: a mixer or a sanctioned address
        must still be ranked and labelled rather than treated as a venue.
        """
        chain_key = chain.lower()
        return frozenset(
            address
            for (entry_chain, address), entity in self._entities.items()
            if entry_chain == chain_key and entity.kind == kind
        )

    def kinds(self) -> dict[str, int]:
        """How many addresses the file carries of each kind, for the methods page."""
        counts: dict[str, int] = {}
        for entity in self._entities.values():
            counts[entity.kind] = counts.get(entity.kind, 0) + 1
        return counts


def _node_is_exchange(role: str | None, tags: list[str]) -> bool:
    tagset = {role or ""} | set(tags)
    return bool(tagset & EXCHANGE_ROLE_TAGS)


def _fmt_ts(value: int | None) -> str:
    if value is None:
        return "unknown time"
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(value))


def build_complaint_package(
    payload: SankeyPayload,
    *,
    complainant_name: str | None = None,
    complaint_reference: str | None = None,
    registry: ExchangeRegistry | None = None,
    now: int | None = None,
) -> ComplaintPackage:
    generated_at = now if now is not None else int(time.time())
    md = payload.metadata
    chain_key = md.chain
    chain_name = get_chain_config(chain_key).display_name
    nodes = {node.id.lower(): node for node in payload.nodes}

    # --- exchange touchpoints ---
    touchpoints: list[ExchangeTouchpoint] = []
    for node in payload.nodes:
        if not _node_is_exchange(node.role, node.tags):
            continue
        registry_name = registry.name_for(chain_key, node.id) if registry else None
        related = [
            link
            for link in payload.links
            if _endpoint_matches(payload, link, node.id)
        ]
        timestamps = [link.timestamp for link in related if link.timestamp is not None]
        touchpoints.append(
            ExchangeTouchpoint(
                address=node.id,
                exchange_name=registry_name or node.subtitle,
                transfer_count=len(related) or int(node.total_in + node.total_out > 0),
                total_value=round(sum(link.value for link in related), 8),
                first_seen_at=min(timestamps) if timestamps else None,
                last_seen_at=max(timestamps) if timestamps else None,
            )
        )

    # --- timeline ---
    ordered_links = sorted(payload.links, key=lambda link: (link.timestamp is None, link.timestamp or 0))
    timeline: list[TimelineEntry] = []
    for link in ordered_links[:TIMELINE_LIMIT]:
        source = _node_label(payload, link.source)
        target = _node_label(payload, link.target)
        token = link.token or "tokens"
        timeline.append(
            TimelineEntry(
                timestamp=link.timestamp,
                description=f"{source} sent {round(link.value, 6)} {token} to {target} (tx {link.tx_hash})",
            )
        )

    # --- suspected wallets from findings ---
    target_key = md.target.lower()
    suspected: list[str] = []
    for finding in payload.anomalies:
        for candidate in [finding.node, *finding.path]:
            if candidate and candidate.startswith("0x") and candidate.lower() != target_key and candidate not in suspected:
                suspected.append(candidate)

    findings_summary = [
        f"{finding.type} ({finding.severity}): {finding.description}" for finding in payload.anomalies
    ]

    # --- freeze requests ---
    freeze_requests = [
        _build_freeze_request(
            touchpoint=touchpoint,
            chain_name=chain_name,
            nodes=nodes,
            complaint_reference=complaint_reference,
            complainant_name=complainant_name,
            profile=md.analysis_profile,
        )
        for touchpoint in touchpoints
    ]

    # --- plain-language summary ---
    summary = _plain_language_summary(
        payload=payload,
        chain_name=chain_name,
        touchpoints=touchpoints,
        suspected=suspected,
    )

    recommended_actions = [
        "File or update the police/NCRP complaint with this report and the transaction list attached.",
    ]
    if freeze_requests:
        recommended_actions.append(
            f"Send the attached freeze request(s) to the {len(freeze_requests)} exchange/custodian compliance team(s) immediately; speed matters more than completeness."
        )
    if suspected:
        recommended_actions.append(
            "Add the suspected wallets to the watchlist to get alerts on any further movement."
        )
    recommended_actions.append("Preserve all evidence: export the JSON case package and store it unchanged.")

    return ComplaintPackage(
        title=f"Fund trace report for {md.target}",
        generated_at=generated_at,
        chain=chain_key,
        target=md.target,
        complainant_name=complainant_name,
        complaint_reference=complaint_reference,
        plain_language_summary=summary,
        timeline=timeline,
        suspected_wallets=suspected,
        exchange_touchpoints=touchpoints,
        freeze_requests=freeze_requests,
        findings_summary=findings_summary,
        recommended_actions=recommended_actions,
    )


def _endpoint_matches(payload: SankeyPayload, link, node_id: str) -> bool:
    source = _node_label(payload, link.source)
    target = _node_label(payload, link.target)
    return source.lower() == node_id.lower() or target.lower() == node_id.lower()


def _node_label(payload: SankeyPayload, index: int) -> str:
    if 0 <= index < len(payload.nodes):
        node = payload.nodes[index]
        return node.label or node.id
    return f"node-{index}"


FREEZE_OPENINGS: dict[str, str] = {
    "incident_response": (
        "We are investigating the movement of suspected criminal proceeds traced on {chain}."
    ),
    "defi_audit": (
        "We are reviewing the activity of a wallet on {chain} as part of a DeFi protocol audit. "
        "This letter asserts no theft and names no victim: the wallet below is the subject of the "
        "review, not a complainant."
    ),
    "compliance_reporting": (
        "We are reviewing the activity of a wallet on {chain} for compliance reporting. This letter "
        "asserts no theft and names no victim: the wallet below is the subject of the review, not a "
        "complainant."
    ),
}


FREEZE_SUBJECTS: dict[str, str] = {
    "incident_response": "Urgent: freeze and KYC preservation request - suspected fraud proceeds ({reference})",
    "defi_audit": (
        "Review request: wallet activity under a DeFi protocol audit - freeze and record preservation ({reference})"
    ),
    "compliance_reporting": (
        "Review request: wallet activity for compliance reporting - freeze and record preservation ({reference})"
    ),
}

DEFAULT_FREEZE_SUBJECT = "Review request: wallet activity and record preservation ({reference})"


def _freeze_subject(*, profile: AnalysisProfile, reference: str) -> str:
    """The line a compliance team reads first, held to the same rule as the body.

    If the body cannot claim a theft, the subject above it cannot either: the
    audit and compliance profiles describe a review, and a profile added later
    inherits that description rather than the fraud framing.
    """

    template = FREEZE_SUBJECTS.get(profile, DEFAULT_FREEZE_SUBJECT)
    return template.format(reference=reference)


# A profile added later inherits the cautious opening, never the theft framing:
# the accident to avoid is a new review type quietly claiming a crime.
DEFAULT_FREEZE_OPENING = (
    "We are reviewing the activity of a wallet on {chain} as part of an assessment. This letter "
    "asserts no theft and names no victim: the wallet below is the subject of the review, not a "
    "complainant."
)


def _freeze_opening(*, profile: AnalysisProfile, chain_name: str) -> str:
    """The first sentence of a freeze letter, which has to match its profile.

    Every letter used to open by asserting funds were taken from the traced
    wallet. Under the audit and compliance profiles the entered address is the
    subject of a review, not a victim, so that sentence stated a theft the case
    never claimed - in the one document that leaves the tool and reaches an
    outside party. A freeze request built on a misidentified victim is one the
    exchange discards, or acts on.
    """

    template = FREEZE_OPENINGS.get(profile, DEFAULT_FREEZE_OPENING)
    return template.format(chain=chain_name)


def _build_freeze_request(
    *,
    touchpoint: ExchangeTouchpoint,
    chain_name: str,
    nodes: dict[str, object],
    complaint_reference: str | None,
    complainant_name: str | None,
    profile: AnalysisProfile,
) -> FreezeRequestDraft:
    node = nodes.get(touchpoint.address.lower())
    tx_hashes: list[str] = []
    if node is not None:
        tx_hashes = list(getattr(node, "tx_hashes", []) or [])[:EVIDENCE_TX_LIMIT]
    reference = complaint_reference or "[complaint/FIR reference]"
    complainant = complainant_name or "[complainant name]"
    platform = touchpoint.exchange_name or "your platform"
    subject = _freeze_subject(profile=profile, reference=reference)
    body = (
        f"To the Compliance / Law Enforcement Response Team ({platform}),\n\n"
        + _freeze_opening(profile=profile, chain_name=chain_name)
        + "\n"
        f"The following wallet, associated with your platform, received funds linked to this case:\n\n"
        f"  Address: {touchpoint.address}\n"
        f"  First seen: {_fmt_ts(touchpoint.first_seen_at)}\n"
        f"  Last seen: {_fmt_ts(touchpoint.last_seen_at)}\n"
        f"  Transfers in scope: {touchpoint.transfer_count}"
        + (f", total value traced: {touchpoint.total_value}\n" if touchpoint.total_value else "\n")
        + "\nTransaction evidence:\n"
        + ("\n".join(f"  - {tx}" for tx in tx_hashes) if tx_hashes else "  - see attached case report")
        + "\n\nRequested actions:\n"
        "1. Immediately freeze funds in the account(s) associated with the address above.\n"
        "2. Preserve KYC records, withdrawal logs and IP/device logs for the associated account(s), for disclosure upon lawful request.\n"
        "3. Confirm receipt of this request and assign a case number.\n\n"
        f"Reference: {reference}\nComplainant: {complainant}\n\n"
        "This request is generated from a blockchain tracing report; verify all details against your own records."
    )
    return FreezeRequestDraft(
        exchange_address=touchpoint.address,
        exchange_name=touchpoint.exchange_name,
        subject=subject,
        body=body,
        evidence_tx_hashes=tx_hashes,
    )


def _plain_language_summary(
    *,
    payload: SankeyPayload,
    chain_name: str,
    touchpoints: list[ExchangeTouchpoint],
    suspected: list[str],
) -> list[str]:
    md = payload.metadata
    lines = [
        f"This report traces the wallet {md.target} on {chain_name}, covering blocks {md.from_block} to {md.to_block}.",
        f"The analysis decoded {md.decoded_event_count} token/NFT transfers and mapped {md.graph_node_count} wallets and {md.graph_link_count} transfers between them.",
    ]
    if payload.anomalies:
        lines.append(f"{len(payload.anomalies)} suspicious pattern(s) were flagged:")
        for finding in payload.anomalies[:5]:
            lines.append(f"- {finding.type.replace('_', ' ')} ({finding.severity}): {finding.description}.")
    else:
        lines.append("No known suspicious patterns were flagged in this window.")
    if touchpoints:
        for touchpoint in touchpoints[:3]:
            name_part = f" ({touchpoint.exchange_name})" if touchpoint.exchange_name else ""
            lines.append(
                f"Funds reached {touchpoint.address}{name_part}, which looks like an exchange or custodian wallet, around {_fmt_ts(touchpoint.last_seen_at)}. A draft freeze request is attached."
            )
    else:
        lines.append("No exchange or custodian wallets were identified in this window; widen the block range or trace depth if funds are still moving.")
    if suspected:
        lines.append(f"{len(suspected)} wallet(s) are listed as suspects and should be watched for further movement.")
    lines.append("Next step: attach this summary and the transaction timeline to the official complaint, and send the freeze request(s) without delay.")
    return lines
