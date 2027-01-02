from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from app.core.addressing import is_tron_address
from app.core.chains import CHAIN_REGISTRY, get_chain_config


ADDRESS_RE = re.compile(r"^0x[a-fA-F0-9]{40}$")
TX_HASH_RE = re.compile(r"^0x[a-fA-F0-9]{64}$")
# TRON transaction ids are the same 32 bytes without the 0x prefix.
TRON_TX_HASH_RE = re.compile(r"^[a-fA-F0-9]{64}$")
AnalysisProfile = Literal["defi_audit", "incident_response", "compliance_reporting"]


class HeuristicThresholds(BaseModel):
    """Tunable cutoffs for the forensic heuristics.

    Defaults preserve the original rule behaviour; override per request (POST
    /api/analyze) to trade recall for precision on a specific case.
    """

    model_config = ConfigDict(extra="forbid")

    peel_ratio: float = Field(default=0.9, ge=0.0, le=1.0)
    peel_min_path_length: int = Field(default=3, ge=2)
    flash_loan_in_out_ratio: float = Field(default=0.8, ge=0.0, le=1.0)
    flash_loan_min_batch: int = Field(default=2, ge=2)
    drain_ratio: float = Field(default=0.8, ge=0.0, le=1.0)
    drain_high_severity_ratio: float = Field(default=0.95, ge=0.0, le=1.0)
    rug_drain_ratio: float = Field(default=0.9, ge=0.0, le=1.0)
    rug_min_recipients: int = Field(default=3, ge=1)
    bridge_min_events: int = Field(default=6, ge=1)
    bridge_min_counterparties: int = Field(default=5, ge=1)
    splitter_min_recipients: int = Field(default=6, ge=2)
    splitter_high_severity_recipients: int = Field(default=10, ge=2)


class AnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str = Field(min_length=34, max_length=66)
    from_block: int = Field(ge=0)
    to_block: int | Literal["latest"] = "latest"
    max_depth: int = Field(default=2, ge=0, le=4)
    # A duration, not a block count: 24s is two Ethereum blocks and eight
    # TRON blocks, which is the point. Converted per chain in one place.
    narrow_window_seconds: float = Field(default=24.0, ge=0, le=1200)
    analysis_profile: AnalysisProfile = "incident_response"
    # Whether the caller picked that profile or took the default. A defaulted
    # run is a wallet trace, not an incident response, and the report says so
    # rather than labelling a stranger's case with a profile they did not choose.
    profile_chosen: bool = False
    chain: str = "ethereum"
    max_total_logs: int | None = Field(default=None, ge=1, le=100_000)
    thresholds: HeuristicThresholds | None = None
    use_cache: bool = True
    incident_started_at: datetime | None = None
    complaint_received_at: datetime | None = None

    @field_validator("target")
    @classmethod
    def validate_target(cls, value: str) -> str:
        candidate = value.strip()
        if ADDRESS_RE.match(candidate) or TX_HASH_RE.match(candidate) or TRON_TX_HASH_RE.match(candidate):
            return candidate
        if is_tron_address(candidate):
            return candidate
        raise ValueError(
            "target must be a 20-byte EVM address, a TRON address (T...), or a 32-byte transaction hash"
        )

    @model_validator(mode="after")
    def validate_target_for_chain(self) -> "AnalyzeRequest":
        family = get_chain_config(self.chain).family
        if family == "tron":
            if not (is_tron_address(self.target) or TRON_TX_HASH_RE.match(self.target)):
                raise ValueError("target must be a TRON address (T...) or a 32-byte TRON transaction hash")
        elif not (ADDRESS_RE.match(self.target) or TX_HASH_RE.match(self.target)):
            raise ValueError(
                f"target must be a 20-byte address or 32-byte transaction hash on {self.chain}"
            )
        return self

    @field_validator("chain")
    @classmethod
    def validate_chain(cls, value: str) -> str:
        key = value.strip().lower()
        if key not in CHAIN_REGISTRY:
            raise ValueError(f"chain must be one of: {', '.join(sorted(CHAIN_REGISTRY))}")
        return key

    @field_validator("to_block", mode="before")
    @classmethod
    def validate_to_block(cls, value: object) -> int | Literal["latest"]:
        if isinstance(value, str):
            trimmed = value.strip()
            # An emptied To-block field means "scan up to the latest block".
            if not trimmed or trimmed == "latest":
                return "latest"
            if trimmed.isdigit():
                return int(trimmed)
        if isinstance(value, int):
            return value
        raise ValueError("to_block must be an integer block number or 'latest'")

    @computed_field
    @property
    def target_type(self) -> Literal["address", "transaction"]:
        return (
            "transaction"
            if TX_HASH_RE.match(self.target) or TRON_TX_HASH_RE.match(self.target)
            else "address"
        )


class TokenMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contract_address: str
    symbol: str
    decimals: int = Field(default=18, ge=0, le=255)
    # What the contract calls itself when it answers no symbol. A contract that
    # answers neither is not a token a reader can name, and the report says so
    # rather than inventing a word for it.
    name: str | None = None


class DecodedTransferEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contract_address: str
    # A native row is the chain's own coin moving, which carries no token
    # contract and no Transfer log: it is read from the transaction's value and
    # from internal calls. Keeping it a first-class event type, rather than a
    # token row with a placeholder symbol, is what lets the graph and the report
    # say which of the two a reader is looking at.
    event_type: Literal["erc20_transfer", "erc721_transfer", "trc20_transfer", "native_transfer"]
    asset_standard: Literal["ERC20", "ERC721", "TRC20", "NATIVE"]
    from_address: str
    to_address: str
    value_raw: int = Field(ge=0)
    amount: float = Field(ge=0)
    token_symbol: str
    decimals: int = Field(ge=0, le=255)
    token_name: str | None = None
    token_id: int | None = None
    block_number: int = Field(ge=0)
    block_timestamp: int = Field(ge=0)
    tx_hash: str
    log_index: int = Field(ge=0)
    depth: int = Field(default=0, ge=0, le=4)


class WalletEntity(BaseModel):
    """What an address is, who published that, and when it was read.

    Attribution sits beside the risk ranking rather than replacing it: a score
    says where a wallet sits in the flow, and this says who controls it. Every
    label carries the source URL and the date it was read, because an exchange
    rotates hot wallets and a sanctions list changes, so a label is a lead to
    re-check rather than a fact about today.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    kind: Literal["exchange", "custodian", "mixer", "bridge", "sanctioned", "scam"]
    # The words the source used, kept verbatim so a reader can open the URL and
    # read the same tag rather than trusting a paraphrase.
    label: str
    source_url: str
    retrieved_at: str
    note: str | None = None


class GraphNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    kind: Literal["wallet", "transaction"] = "wallet"
    subtitle: str | None = None
    detail: str | None = None
    total_in: float = 0.0
    total_out: float = 0.0
    # What the drawn edges actually carry. The totals above cover the whole case,
    # so a node whose outflows fell outside the visible graph used to show an
    # outflow it did not draw: a number with no line under it reads as complete
    # and is not.
    shown_in: float = 0.0
    shown_out: float = 0.0
    totals_partial: bool = False
    totals_note: str | None = None
    role: str | None = None
    tags: list[str] = Field(default_factory=list)
    risk_score: float = Field(default=0.0, ge=0.0, le=1.0)
    tx_hashes: list[str] = Field(default_factory=list)
    report_hint: str | None = None
    # Who controls this wallet, when a public source says so.
    entity: WalletEntity | None = None


class GraphLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: int
    target: int
    value: float = Field(ge=0)
    tx_hash: str
    tx_hashes: list[str] = Field(default_factory=list)
    token: str
    # The token's own contract. A letter that names a token the decoder could
    # not resolve has to print the contract rather than a placeholder symbol.
    contract_address: str | None = None
    kind: Literal["wallet_to_transaction", "transaction_to_wallet", "wallet_to_wallet"] = "wallet_to_transaction"
    asset_standard: str = ""
    event_type: str = ""
    token_id: int | None = None
    timestamp: int | None = None
    # The block the transfer landed in. A freeze request has to name it, and
    # the sender's own history is not evidence of where the transfer sat.
    block_number: int | None = Field(default=None, ge=0)
    transfer_count: int = Field(default=1, ge=1)


class AnomalyFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["peeling_chain", "splitter_mixer", "flash_loan", "liquidity_drain", "rug_pull", "bridge_activity"]
    severity: Literal["low", "medium", "high"]
    description: str
    node: str | None = None
    path: list[str] = Field(default_factory=list)
    tx_hashes: list[str] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)
    # A finding computed from a wallet whose transfer rows were cut is a weaker
    # claim than one computed from the whole list, and the reader has to see
    # that on the finding rather than in a payload warning nobody opens.
    partial: bool = False
    partial_note: str | None = None


class RuleOutcome(BaseModel):
    """Why a rule produced nothing, or produced less than its conditions allow.

    An empty findings panel looks identical to a clean case. This is the record
    of what each rule saw and which single condition excluded the rest, so an
    investigator can tell "nothing happened" from "the rule could not look".
    """

    model_config = ConfigDict(extra="forbid")

    rule: str
    findings: int = 0
    candidates: int = 0
    declined_by: str | None = None
    counts: dict[str, int] = Field(default_factory=dict)
    note: str | None = None


class WalletFeatureVector(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str
    address: str
    contract_address: str
    token_symbol: str
    event_count: int = Field(ge=0)
    total_in: float = Field(ge=0)
    total_out: float = Field(ge=0)
    unique_counterparty_count: int = Field(ge=0)
    out_in_ratio: float = Field(ge=0)
    max_outgoing_fanout: int = Field(ge=0)
    max_same_block_in_out_ratio: float = Field(ge=0, le=1)
    first_block: int | None = Field(default=None, ge=0)
    last_block: int | None = Field(default=None, ge=0)


class ProtocolRoleFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str
    role: Literal[
        "swap_router_candidate",
        "liquidity_pool_candidate",
        "dispersal_hub",
        "collector_wallet",
        "exchange_candidate",
        "bridge_candidate",
    ]
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: dict[str, Any] = Field(default_factory=dict)


class RankedDispersalCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str
    rank: int = Field(ge=1)
    score: float = Field(ge=0.0, le=1.0)
    # Units summed across every asset the wallet moved. It is not money, it is not
    # a quantity of anything, and there is no price source to make it one, so it
    # is kept for ordering only and never printed. The two counts below are what
    # the case file shows instead: both are true without a price.
    total_value: float = Field(default=0.0, ge=0.0)
    asset_count: int = Field(default=0, ge=0)
    transfer_count: int = Field(default=0, ge=0)
    hops: int = Field(default=1, ge=1)
    is_exchange: bool = False
    # Set when a source names the wallet: a venue is not a suspect, and a
    # labelled mixer or sanctioned address is a different reading from a score.
    entity: WalletEntity | None = None
    justification: str
    # Same vocabulary as AnomalyFinding: the number on the card is a total over
    # a transfer list that was cut, and a reader who quotes it has to know.
    partial: bool = False
    partial_note: str | None = None
    # True when the row was added to a thin list rather than flagged by a rule.
    # The card says so on the row, and the action line counts them, because a
    # wallet added to fill the list is a place the value passed through, not a
    # suspect and not a finding.
    top_up: bool = False


class UseCaseReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: AnalysisProfile
    title: str
    summary: str
    key_metrics: dict[str, Any] = Field(default_factory=dict)
    highlights: list[str] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)
    # The paragraph a complainant reads first: what happened to the money, where
    # it went and where it stopped, in words that do not assume the reader knows
    # what a hop is. Built from the trace, so it can only say what the trace found.
    plain_summary: str | None = None
    protocol_roles: list[ProtocolRoleFinding] = Field(default_factory=list)
    ranked_dispersal_candidates: list[RankedDispersalCandidate] = Field(default_factory=list)
    report_version: str = "1.1.0"


class CaseOutcome(BaseModel):
    """What a case turned out to be, recorded by the person who worked it.

    Nothing in this product recorded a judgement until now, which is why the risk
    model can only ever learn from public post-mortems: every case solved in the
    tool produced data and labelled none of it. This is the smallest honest place
    for that judgement to go - who was the attacker, who was flagged and was not,
    and whether the case was decided at all.
    """

    model_config = ConfigDict(extra="forbid")

    verdict: Literal["solved", "inconclusive"] = "inconclusive"
    # The wallets the investigator concluded took the money. Not a guess and not
    # a ranking: a named conclusion.
    attacker_wallets: list[str] = Field(default_factory=list)
    # Wallets the tool ranked or flagged that the investigator cleared. These are
    # the labels a false-positive measurement needs.
    cleared_wallets: list[str] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=4000)
    recorded_at: datetime | None = None


class AnalysisMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # What the amounts on the canvas are denominated in. The canvas prints no
    # suffix, so this is the one place the page can say it.
    amount_unit_name: str | None = None
    amount_unit_line: str | None = None
    # Why a row is not in any total below. Every decoded transfer gets a
    # disposition, and the ones that were not admitted are listed here with the
    # reason, so a reader can ask the payload instead of asking us. Capped, with
    # the counts carrying the full picture when a case has thousands.
    exclusions: dict[str, int] = Field(default_factory=dict)
    excluded_transfers: list[dict] = Field(default_factory=list)
    # What the graph itself left out, in one sentence. The graph used to be drawn
    # from every decoded row while the report spoke about the admitted ones, so
    # the picture and the prose described different data.
    graph_excluded_note: str | None = None
    # What the graph draws that the trail did not follow, in one sentence. The
    # trail leaves dust out and the graph draws it, so a reader comparing the two
    # was comparing different data with nothing saying so. Composed on the server
    # so the API and the page carry the same sentence rather than two.
    graph_dust_note: str | None = None
    # The build that produced this payload. Stamped so a document can say what
    # made it, and so a stale one is provable rather than inferred.
    build: str | None = None

    chain: str = "ethereum"
    target: str
    target_type: Literal["address", "transaction"]
    analysis_profile: AnalysisProfile
    # The range that was actually read. A capped window is the normal case for
    # anyone pasting a range from a case note, and the document has to print
    # what it read, not what it was asked for.
    from_block: int
    to_block: int | Literal["latest"]
    requested_from_block: int | None = None
    requested_to_block: int | None = None
    max_depth: int
    raw_log_count: int
    decoded_event_count: int
    # How many of the decoded rows are native value movements rather than
    # token transfers. A window that moved only the chain's own coin has
    # raw_log_count 0 and this count above 0, and the report says so instead
    # of reading as an empty case.
    native_transfer_count: int = Field(default=0, ge=0)
    graph_node_count: int
    graph_link_count: int
    full_graph_node_count: int = 0
    full_graph_link_count: int = 0
    visible_graph_node_count: int = 0
    visible_graph_link_count: int = 0
    cache_status: Literal["disabled", "hit", "miss"] = "disabled"
    # Where the wall clock went, and how many provider calls it took to get
    # there. A trace's cost is round trips, and a number per phase is what makes
    # the biggest one obvious instead of arguable.
    stage_seconds: dict[str, float] = Field(default_factory=dict)
    provider_calls: dict[str, int] = Field(default_factory=dict)
    timeline_start_at: datetime | None = None
    timeline_end_at: datetime | None = None
    feature_schema_version: str = "cupel.transfer.v1"
    feature_count: int = Field(default=0, ge=0)
    report_version: str = "1.1.0"
    warnings: list[str] = Field(default_factory=list)
    coverage: TraceCoverage | None = None


class ExitHop(BaseModel):
    """First transfer out of the traced wallet that is not infrastructure."""

    model_config = ConfigDict(extra="forbid")

    address: str
    tx_hash: str
    block_number: int = Field(ge=0)
    amount: float = Field(ge=0)
    token_symbol: str
    # "NATIVE" when the hop moved the chain's own coin rather than a token, so a
    # reader of this one line knows which of the two they are looking at.
    asset_standard: str | None = None
    skipped_addresses: list[str] = Field(default_factory=list)
    # What the receiving wallet is, when a source names it. An exit hop that is
    # an exchange hot wallet is where the money stopped, not a suspect.
    entity: WalletEntity | None = None
    # How many distinct assets left for this wallet in this block. The card names
    # the one that carries the most value and says how many others went with it,
    # rather than letting the first row by log index speak for all of them.
    assets_in_hop: int = Field(default=0, ge=0)


class MlRiskDriver(BaseModel):
    """One feature's push on a wallet's risk score, in log-odds."""

    model_config = ConfigDict(extra="forbid")

    feature: str
    label: str
    value: float
    weight: float
    contribution: float
    direction: Literal["raises", "lowers"]


class MlWalletRisk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rank: int = Field(ge=1)
    address: str
    score: float = Field(ge=0.0, le=1.0)
    band: Literal["low", "medium", "high"]
    hops_from_exit_hop: int | None = Field(default=None, ge=1)
    # Which provider read this wallet's widened history, so a note that says
    # some rows came from a second source can name them instead of counting them.
    history_source: str | None = None
    # The provider that was asked first and refused, when this row's history came
    # through a stand-in. The page reads it, and until now nothing set it, so the
    # row could never say which source it fell back from.
    history_fallback_from: str | None = None
    # How many transfers this wallet's features were built on. A score is a
    # function of that list, so the reader is told how long the list was.
    transfers_used: int | None = Field(default=None, ge=0)
    # One plain sentence when the list is short enough that the score would move
    # on a single transfer. None on a wallet with a full history.
    evidence_note: str | None = None
    drivers: list[MlRiskDriver] = Field(default_factory=list)
    # Attribution, beside the score: who controls this wallet, if a public
    # source names it. A ranked wallet that turns out to be a venue is not a
    # suspect, and a labelled mixer or sanctioned address is a harder fact than
    # any score.
    entity: WalletEntity | None = None
    evidence_tx_hashes: list[str] = Field(default_factory=list)
    explanation: str
    # Every weighted contribution that produced this score, not only the three
    # shown in the row, plus the intercept. Without them the arithmetic in the
    # exported document did not reconcile: two rows could show the same three
    # drivers, sum to the same log-odds, and print two different bands, because
    # the other three contributions were missing from the artefact entirely.
    contributions: list["MlRiskDriver"] = Field(default_factory=list)
    intercept: float = 0.0


class MlRecipient(BaseModel):
    """A wallet that only received inside the case window, so it carries no score.

    Reported so the investigator still sees where the money went, without a
    number that would read as a judgement about the wallet.
    """

    model_config = ConfigDict(extra="forbid")

    address: str
    received_from: str
    amount: float = Field(ge=0)
    token_symbol: str
    block_number: int = Field(ge=0)
    tx_hash: str
    hops_from_exit_hop: int | None = Field(default=None, ge=1)
    # Who controls the wallet that received, when a public source names it: an
    # exchange deposit or a sanctioned address reads differently from a stranger.
    entity: WalletEntity | None = None


class NativeStructuralRank(BaseModel):
    """One wallet in the structural order of a native-value case.

    No score, because there is no fitted model for the chain's own coin. The row
    says what the wallet did with the case's money and how much of it, and the
    order is a rule stated in the report rather than a number that looks fitted.
    """

    model_config = ConfigDict(extra="forbid")

    rank: int = Field(ge=1)
    address: str
    role: Literal["holds_value", "passed_value_on", "funded_the_case"]
    received: float = Field(ge=0)
    sent: float = Field(ge=0)
    net: float
    token_symbol: str
    hops_from_root: int | None = Field(default=None, ge=1)
    first_block: int = Field(ge=0)
    last_block: int = Field(ge=0)
    tx_hashes: list[str] = Field(default_factory=list)
    justification: str
    # The received and sent totals are sums over the rows this case kept. When
    # the address's own list was cut, those totals are partial, and a partial
    # value must never be readable as a whole one.
    partial: bool = False
    partial_note: str | None = None
    # Who controls this wallet, when a public source names it.
    entity: WalletEntity | None = None


class MlRiskAssessment(BaseModel):
    """Model ranking for one case, led by the structural exit hop."""

    model_config = ConfigDict(extra="forbid")

    chain: str = "ethereum"
    model_name: str
    model_version: str
    trained_on: str
    feature_schema_version: str
    decision_threshold: float = Field(ge=0.0, le=1.0)
    exit_hop: ExitHop | None = None
    ranking: list[MlWalletRisk] = Field(default_factory=list)
    # A case that moved the chain's own coin has no fitted model behind it, so
    # the wallets are put in a stated structural order instead. Empty on every
    # case the model scores, which is every token case.
    structural_order: list[NativeStructuralRank] = Field(default_factory=list)
    recipients: list[MlRecipient] = Field(default_factory=list)
    recipients_total: int = Field(default=0, ge=0)
    window_only_note: str | None = None
    # Set when any widened wallet was read from a second source because the
    # first refused the read. A ranking assembled from two sources is a
    # different claim from one read straight through, and it says so here.
    history_fallback_note: str | None = None
    # A wallet whose first read was refused and whose second answered is
    # complete data, and the count says how much of the list took two asks.
    history_retry_note: str | None = None
    wallets_scored: int = Field(default=0, ge=0)
    # The artifact's own flag, carried so a machine reading this response can
    # tell a provisional ranking from a settled one without reading the card.
    provisional: bool = False
    # False when this build has no ranking model at all, which is a different
    # statement from "this chain is not ranked": one is a missing install, the
    # other is a decision about the chain.
    ranking_installed: bool = True
    note: str


class TransferCoverage(BaseModel):
    """One address whose transfer list was cut short, and by how much.

    The cut is by value, not by time: the transfers that survive are the
    largest ones, so a big exit is never dropped in favour of a thousand dust
    rows. The counts here say exactly what was left out so a downstream reader
    can tell a complete wallet from a partial one.
    """

    model_config = ConfigDict(extra="forbid")

    address: str
    reason: Literal["value_cap", "page_budget"]
    total_rows: int = Field(ge=0)
    kept_rows: int = Field(ge=0)
    dropped_rows: int = Field(ge=0)
    dropped_value: float | None = Field(default=None, ge=0)
    largest_dropped_value: float | None = Field(default=None, ge=0)
    token_symbol: str | None = None


class TraceCoverage(BaseModel):
    """How much of a case the fetch actually reached.

    ``inflow_from_unqueried_wallets`` is the part of the root's inflow that
    comes from wallets whose own transfers were never fetched, so its
    provenance cannot be checked. It is the number that says whether a claim
    like "this wallet's money came from the root" can be made at all.
    """

    model_config = ConfigDict(extra="forbid")

    requested_depth: int = Field(default=0, ge=0)
    depth_reached: int = Field(default=0, ge=0)
    # How much of the requested window the token read covered, and why the rest
    # was not read. A total built on part of a window is a floor, and the reader
    # is told how much of the window it is a floor over.
    blocks_requested: int = Field(default=0, ge=0)
    blocks_read_for_tokens: int = Field(default=0, ge=0)
    blocks_not_read: int = Field(default=0, ge=0)
    blocks_not_read_reason: Literal["cap", "provider", "budget", "none"] = "none"
    window_cut_note: str | None = None
    wallets_discovered: int = Field(default=0, ge=0)
    wallets_queried: int = Field(default=0, ge=0)
    wallets_not_queried: int = Field(default=0, ge=0)
    inflow_from_unqueried_wallets: float = Field(default=0.0, ge=0)
    inflow_from_unqueried_share: float = Field(default=0.0, ge=0.0, le=1.0)
    truncated: list[TransferCoverage] = Field(default_factory=list)
    # Set when the walk stopped itself rather than finishing. "time" means come
    # back with a smaller case or later; the note says what was covered, because
    # a partial trace that says so is still usable and a silent one is not.
    stopped_early: bool = False
    stopped_reason: Literal["time", "addresses"] | None = None
    stopped_note: str | None = None


class WalletConservation(BaseModel):
    """Inflow, outflow and the balance the wallet started the window with."""

    model_config = ConfigDict(extra="forbid")

    address: str
    token_symbol: str | None = None
    inflow: float = Field(default=0.0, ge=0)
    outflow: float = Field(default=0.0, ge=0)
    opening_balance: float | None = None
    closing_balance: float | None = None
    retained: float | None = None
    # outflow / (opening balance + inflow): 1.0 is a pure pass-through and
    # anything above 1.0 is value the fetch cannot account for.
    outflow_ratio: float | None = None
    balance_method: Literal["live", "derived_from_live", "not_available"] = "not_available"
    complete: bool = True
    note: str | None = None


class ConservationReport(BaseModel):
    """Per-wallet conservation, as a sanity check on a trace.

    Conservation is not a finding. It says whether the transfers the trace saw
    can explain the value that moved, and it is reported as coverage so a
    reader can tell "this wallet passed value through" from "this wallet looks
    like it created value because the fetch started after its balance did".
    """

    model_config = ConfigDict(extra="forbid")

    token_symbol: str | None = None
    window_start_block: int = Field(default=0, ge=0)
    window_end_block: int = Field(default=0, ge=0)
    window_ends_at_head: bool = True
    wallets: list[WalletConservation] = Field(default_factory=list)
    conserving_wallets: int = Field(default=0, ge=0)
    wallets_needing_opening_balance: int = Field(default=0, ge=0)
    unexplained_wallets: list[str] = Field(default_factory=list)
    balance_lookups: int = Field(default=0, ge=0)
    balance_lookup_limit: int = Field(default=0, ge=0)


class TrailHop(BaseModel):
    """One forward step of the trail, with the timing that justifies it."""

    model_config = ConfigDict(extra="forbid")

    depth: int = Field(ge=1)
    from_address: str
    to_address: str
    amount: float = Field(ge=0)
    #: The part of ``amount`` that arrived from the trail rather than from the
    #: wallet's own business. A hub that moves a million cannot be credited with
    #: a million just because the trail passed through it.
    attributed_amount: float = Field(default=0.0, ge=0)
    token_symbol: str
    tx_hash: str
    block_number: int = Field(ge=0)
    timestamp: int | None = None
    # Seconds between the inflow that funded this wallet and this payout.
    lag_seconds: int | None = None
    method: Literal["direct", "time_adjacent_peel", "time_fifo"] = "direct"
    recipient_transfer_count: int = Field(default=0, ge=0)
    recipient_fresh: bool = False


class DustLink(BaseModel):
    """A dust transfer that tags an address seconds from a large payout."""

    model_config = ConfigDict(extra="forbid")

    from_address: str
    tagged_address: str
    dust_amount: float = Field(ge=0)
    anchor_amount: float = Field(ge=0)
    anchor_tx_hash: str
    lag_seconds: int = Field(ge=0)


class TrailOtherOutflow(BaseModel):
    """Value that left the root in a token the trail did not follow.

    The walk follows one token, so every other token, and every NFT, leaving the
    root is outside it. This is counted from the decoded transfers of the whole
    case, not from the drawn graph: the picture keeps only the wallets that
    matter to the reader, and a count taken from it is a count of what was drawn.
    """

    model_config = ConfigDict(extra="forbid")

    token_symbol: str | None = None
    asset_standard: str | None = None
    transfer_count: int = Field(default=0, ge=0)
    total_amount: float = Field(default=0.0, ge=0)


class TrailReport(BaseModel):
    """The forward trail from the root, linked by time and adjacency.

    Amount is a filter here, not a key: an inflow and an outflow are joined
    because one follows the other in time through the same wallet, not because
    their amounts match. That is the only linking rule that survived the real
    case, where every outflow at the main hub had a median of 48 equally valid
    amount matches.
    """

    model_config = ConfigDict(extra="forbid")

    root: str
    #: How many transfers the trail classified as dust and did not follow. The
    #: graph draws them anyway, because it draws every transfer that was read, and
    #: the graph says so using this number rather than leaving a reader to wonder
    #: why the picture and the trail disagree.
    dust_count: int = 0
    #: The token this trail followed. The walk is per-token by construction: a
    #: payout is only a step if it is denominated in this token, so a case that
    #: moved other tokens, or NFTs, has no trail for them. Saying which token was
    #: followed is what keeps a per-token answer from reading as a statement
    #: about the whole wallet.
    token_symbol: str | None = None
    max_hops: int = Field(default=0, ge=0)
    hops: list[TrailHop] = Field(default_factory=list)
    dust_links: list[DustLink] = Field(default_factory=list)
    wallets_on_trail: int = Field(default=0, ge=0)
    value_on_trail: float = Field(default=0.0, ge=0)
    #: Value that left the root in the window, before any attribution.
    root_outflow: float = Field(default=0.0, ge=0)
    #: Value placed on a specific transfer at the deepest hop reached.
    attributed_value: float = Field(default=0.0, ge=0)
    attributed_depth: int = Field(default=0, ge=0)
    attributed_share_of_root: float = Field(default=0.0, ge=0.0, le=1.0)
    case_value: float = Field(default=0.0, ge=0)
    value_share: float = Field(default=0.0, ge=0.0, le=1.0)
    dust_threshold: float = Field(default=0.0, ge=0)
    unattributed_outflows: int = Field(default=0, ge=0)
    #: What left the root in tokens this walk did not follow, from the decoded
    #: transfers rather than from the drawn graph. Without it, "nothing was placed
    #: on a trail" reads as a statement about the wallet.
    other_outflows: list[TrailOtherOutflow] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ValueReadRow(BaseModel):
    """What the trace read of one asset, in that asset's own units.

    The case file says what the trace found; without this it never says what the
    trace read, so a reader cannot tell a quiet window from a window this build
    could not decode. It is the numerator of value coverage, carried on the
    payload so the measurement does not need a second read of the chain.
    """

    model_config = ConfigDict(extra="forbid")

    token_symbol: str
    asset_standard: str = ""
    transfer_count: int = Field(default=0, ge=0)
    amount: float = Field(default=0.0, ge=0)


class SankeyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nodes: list[GraphNode]
    links: list[GraphLink]
    # Per asset, what the decoded transfers carried. Empty on a payload built
    # before this existed, which is why every reader treats empty as unknown
    # rather than as zero.
    value_read: list[ValueReadRow] = Field(default_factory=list)
    anomalies: list[AnomalyFinding]
    rule_outcomes: list[RuleOutcome] = Field(default_factory=list)
    wallet_features: list[WalletFeatureVector] = Field(default_factory=list)
    report: UseCaseReport
    metadata: AnalysisMetadata
    ml_risk: MlRiskAssessment | None = None
    coverage: TraceCoverage | None = None
    conservation: ConservationReport | None = None
    trail: TrailReport | None = None


class CaseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=2000)
    request: AnalyzeRequest
    # The trace the visitor is looking at, when the client sends it. Saving a
    # case used to re-run the analysis from the request, so a visitor who chose
    # to keep a screen could be handed different numbers under the same name -
    # and with to_block=latest, a different block window entirely. When this is
    # present the server stores it rather than analysing again.
    payload: SankeyPayload | None = None


class CaseSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    name: str
    chain: str
    target: str
    analysis_profile: AnalysisProfile
    created_at: int = Field(ge=0)
    notes: str | None = None
    # What the investigator concluded, when they have. The list carries the whole
    # outcome, not a copy of its verdict: the two used to be separate fields, and
    # they disagreed for an evening - the list said solved while the record a
    # reader opened said null. The verdict below is read off this object, so there
    # is one judgement and the list cannot report a different one from the case.
    outcome: "CaseOutcome | None" = None

    @computed_field
    @property
    def verdict(self) -> str | None:
        """The verdict the stored outcome carries, or None when none was recorded."""

        return self.outcome.verdict if self.outcome is not None else None


class CaseRecord(CaseSummary):
    request: AnalyzeRequest
    payload: SankeyPayload

class TimelineEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: int | None = None
    block_number: int | None = Field(default=None, ge=0)
    description: str


class ExchangeTouchpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str
    exchange_name: str | None = None
    transfer_count: int = Field(default=0, ge=0)
    total_value: float = Field(default=0.0, ge=0)
    first_seen_at: int | None = None
    last_seen_at: int | None = None


class FreezeRequestDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exchange_address: str
    exchange_name: str | None = None
    subject: str
    body: str
    evidence_tx_hashes: list[str] = Field(default_factory=list)


class ComplaintPackage(BaseModel):
    """Police/regulator-ready package for a traced incident."""

    model_config = ConfigDict(extra="forbid")

    title: str
    generated_at: int = Field(ge=0)
    chain: str
    target: str
    complainant_name: str | None = None
    complaint_reference: str | None = None
    plain_language_summary: list[str] = Field(default_factory=list)
    timeline: list[TimelineEntry] = Field(default_factory=list)
    suspected_wallets: list[str] = Field(default_factory=list)
    exchange_touchpoints: list[ExchangeTouchpoint] = Field(default_factory=list)
    freeze_requests: list[FreezeRequestDraft] = Field(default_factory=list)
    findings_summary: list[str] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)


class ComplaintReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request: AnalyzeRequest
    complainant_name: str | None = Field(default=None, max_length=200)
    complaint_reference: str | None = Field(default=None, max_length=100)


class WatchlistCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chain: str = "ethereum"
    address: str = Field(min_length=34, max_length=66)
    label: str | None = Field(default=None, max_length=200)

    @field_validator("chain")
    @classmethod
    def validate_chain(cls, value: str) -> str:
        key = value.strip().lower()
        if key not in CHAIN_REGISTRY:
            raise ValueError(f"chain must be one of: {', '.join(sorted(CHAIN_REGISTRY))}")
        return key

    @model_validator(mode="after")
    def validate_address_for_chain(self) -> "WatchlistCreateRequest":
        if get_chain_config(self.chain).family == "tron":
            if not is_tron_address(self.address):
                raise ValueError("address must be a TRON address (T...)")
        elif not ADDRESS_RE.match(self.address):
            raise ValueError("address must be a 20-byte hex address")
        return self


class WatchlistEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    watch_id: str
    chain: str
    address: str
    label: str | None = None
    created_at: int = Field(ge=0)
    last_checked_block: int | None = Field(default=None, ge=0)


class WatchlistAlert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alert_id: str
    watch_id: str
    chain: str
    watched_address: str
    tx_hash: str
    block_number: int = Field(ge=0)
    direction: Literal["incoming", "outgoing"]
    counterparty: str
    detected_at: int = Field(ge=0)
