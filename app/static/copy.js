// Sentences that describe a trace, built from the payload's own numbers.
//
// These live in their own file, with no DOM in reach, for one reason: every copy
// defect this product has had came from a sentence interpolating a field whose
// meaning had changed underneath it, and none of them was caught by a test. A
// pure function can be handed a fixture payload and asked what it says, which is
// the only way a sentence can be tested at all.
//
// Two rules every function here follows:
//   * a clause is emitted only when its precondition holds. No sentence explains
//     a filtering event that did not happen.
//   * a number is named for what it is now, not for what it used to be.

(function (root) {
  function formatAmount(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return "0";
    if (Math.abs(number) >= 1000) {
      return number.toLocaleString(undefined, { maximumFractionDigits: 2 });
    }
    return String(Math.round(number * 1e6) / 1e6);
  }

  function countText(value, noun) {
    const number = Number(value) || 0;
    return `${number} ${noun}${number === 1 ? "" : "s"}`;
  }

  /**
   * The sentence about what the trail did, or did not, follow.
   *
   * The case this was written for: a wallet that sent no Blur Pool at all was
   * described as having sent some below a dust threshold, because the sentence
   * read the threshold and never checked that anything had been filtered. A
   * threshold of zero then printed as "above its dust threshold of 0".
   */
  function trailSentence(input) {
    const hops = Number(input.hops) || 0;
    const rootOutflow = Number(input.rootOutflow) || 0;
    const attributed = Number(input.attributedValue) || 0;
    const transfersRead = Number(input.transfersRead) || 0;
    const dust = Number(input.dustThreshold) || 0;
    const followed = input.followed || "the token carrying most of this case";
    const transferNoun = input.named ? `${input.tokenSymbol} transfer` : "transfer of it";

    if (transfersRead === 0) {
      return (
        "The trail follows one token at a time, and it was not tested here: no transfer was read in this " +
        "window, so there is nothing to follow and nothing to place."
      );
    }
    if (hops && rootOutflow > 0) {
      return (
        `Following ${followed}, ${formatAmount(attributed)} of the ${formatAmount(rootOutflow)} that left the ` +
        `traced wallet is placed on a specific transfer, ${countText(input.attributedDepth, "hop")} out. ` +
        "The rest stops at an earlier hop or is still sitting in a wallet."
      );
    }
    if (!hops && rootOutflow === 0) {
      // Nothing left the wallet in this token. There is no filtering event to
      // explain, and saying there was one invents a fact about the case.
      return (
        `The trail follows one token at a time. It followed ${followed}, and no ${transferNoun} left the traced ` +
        "wallet in this window, so there was nothing to place."
      );
    }
    if (!hops && dust > 0) {
      return (
        `The trail follows one token at a time. It followed ${followed}, and every ${transferNoun} out of the ` +
        `traced wallet in this window was dust: the largest amount it called dust was ${formatAmount(dust)}, ` +
        "so it placed nothing."
      );
    }
    if (!hops) {
      return `Following ${followed}, no payout out of the traced wallet could be linked to the inflow that funded it.`;
    }
    return "";
  }

  /**
   * What a case spanning several assets can and cannot say.
   *
   * There is no price source in this product, so a case with more than one asset
   * can rank amounts inside an asset and cannot rank assets against each other.
   * Any sentence implying a total is inventing a price.
   */
  function multiAssetSentence(input) {
    const assets = (input.valueRead || []).filter((row) => row && row.token_symbol);
    if (assets.length <= 1) return "";
    const stable = assets.filter((row) => (input.stablecoins || []).includes(String(row.token_symbol).toUpperCase()));
    const stableTotal = stable.reduce((sum, row) => sum + (Number(row.amount) || 0), 0);
    const stableTransfers = stable.reduce((sum, row) => sum + (Number(row.transfer_count) || 0), 0);
    const parts = [
      `This case moved ${assets.length} distinct assets. This report carries no price source, so it cannot rank ` +
        "them by value, compare them with each other, or state what the case was worth.",
    ];
    if (stable.length) {
      parts.push(
        `The only priced line it can state is the stablecoin subtotal: ${countText(stableTransfers, "transfer")} ` +
          `totalling ${formatAmount(stableTotal)}.`,
      );
    }
    return parts.join(" ");
  }

  /**
   * What "saved" means where this page is printed.
   *
   * Three sentences used to describe one fact on one screen: the panel promised
   * the case stays until deleted, the banner said saved data may be wiped at any
   * time, and the API said cases were off. On a shared demo the panel was the
   * one that was wrong.
   */
  function savePromise(input) {
    // One promise on both deployments. The demo used to add "on this shared demo
    // the store is not guaranteed: a deploy can wipe saved cases", which was
    // untrue - the store is Postgres and a saved case has outlived ten builds -
    // and it sat beside the button that keeps the case, arguing against pressing
    // it. The retention statements elsewhere on the site are a product decision
    // and are not changed here.
    return "It is saved to your account until you delete it, and only you can read it.";
  }

  /** The stated limits of what this trace reads at all. */
  function statedLimits() {
    return (
      "This report reads ERC-20 transfers and the chain's own coin. ERC-1155 movements are not read, " +
      "so they do not appear here."
    );
  }

  /**
   * Facts the document would state that the payload does not support.
   *
   * The export is the artifact that leaves the building, and the one defect that
   * lived longest - a placeholder token name printed in 36 places - was invisible
   * because nothing compared the document to the payload it came from. This
   * returns the contradictions instead of rendering them.
   */
  function exportContradictions(payload) {
    const problems = [];
    const metadata = (payload && payload.metadata) || {};
    const assets = ((payload && payload.value_read) || []).filter((row) => row && row.token_symbol);

    if (assets.length === 1 && !String(metadata.amount_unit_name || "").trim()) {
      problems.push(
        `the case moves one asset (${assets[0].token_symbol}) but the payload names no unit, so the document would print amounts with nothing beside them`,
      );
    }

    const excluded = metadata.exclusions || {};
    const listed = (metadata.excluded_transfers || []).length;
    const counted = Object.values(excluded).reduce((sum, value) => sum + (Number(value) || 0), 0);
    if (counted && listed && listed !== counted && listed < 50) {
      problems.push(`the payload counts ${counted} excluded transfers but lists ${listed}`);
    }
    if (counted && !metadata.graph_excluded_note) {
      problems.push("the payload excludes transfers but says nothing about what the graph left out");
    }

    const requestedTo = Number(metadata.requested_to_block);
    const readTo = Number(metadata.to_block);
    if (Number.isFinite(requestedTo) && Number.isFinite(readTo) && readTo < requestedTo) {
      const said = (metadata.warnings || []).some((line) => /were read and blocks/.test(String(line)));
      if (!said) problems.push(`blocks ${readTo + 1}-${requestedTo} were requested and not read, and nothing says so`);
    }

    const text = JSON.stringify(payload || {});
    if (text.includes("TKN-000000")) {
      problems.push("the payload still carries the TKN-000000 placeholder name");
    }
    return problems;
  }

  /**
   * Where the ranking stops being a ranking.
   *
   * The model's output is a probability, and at the top of a case several
   * wallets land on the same four decimals. The engine then breaks the tie by
   * address, so the page numbers wallets 1 to 7 where the model has said
   * nothing about their order. This returns the groups the page must not
   * present as an order, and the sentence that says so.
   */
  function tiedRanks(ranking) {
    const rows = ranking || [];
    const groups = new Map();
    rows.forEach((row, index) => {
      const key = Number(row.score).toFixed(6);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(index + 1);
    });
    const ties = [...groups.values()].filter((ranks) => ranks.length > 1);
    if (!ties.length) return { groups: [], sentence: "" };
    const wallets = ties.reduce((sum, ranks) => sum + ranks.length, 0);
    const first = ties[0];
    const sentence =
      `${wallets} of these wallets share a score to four decimals, so their order is the tie-break and not the model. ` +
      (first.length > 1 ? `Ranks ${first[0]} to ${first[first.length - 1]} are indistinguishable.` : "");
    return { groups: ties, sentence };
  }

  /**
   * What the trail's total counts, when it is larger than what left the wallet.
   *
   * On Kyrrex the trail's value is 15,910,272.28 against a root outflow of
   * 7,972,636.14, because it follows the value again at every hop. Nothing in
   * the report said so, and the larger number is the one a client would quote as
   * the size of the loss.
   */
  function trailTotalSentence(input) {
    const onTrail = Number(input.valueOnTrail) || 0;
    const rootOutflow = Number(input.rootOutflow) || 0;
    if (!(onTrail > rootOutflow) || !rootOutflow) return "";
    return (
      `The ${formatAmount(onTrail)} placed on the trail is larger than the ${formatAmount(rootOutflow)} that left ` +
      "the traced wallet because the trail counts the value again at every hop it follows. It is not the size " +
      "of the loss, and it should not be read as one."
    );
  }

  /**
   * What the graph draws that the trail did not follow.
   *
   * The graph draws every transfer that was read; the trail leaves dust out. The
   * two were describing different data with nothing saying so, and the fix is to
   * state the difference rather than to change what the picture is for.
   */
  function graphDustNote(input) {
    const dust = Number(input.dustCount) || 0;
    if (dust <= 0) return "";
    return (
      `This view draws every transfer that was read, including ${dust} the trail treated as dust and did not ` +
      `follow.${input.tokenSymbol ? ` The trail follows ${input.tokenSymbol}.` : ""}`
    );
  }

  const api = { trailSentence, multiAssetSentence, savePromise, statedLimits, exportContradictions, tiedRanks, trailTotalSentence, graphDustNote, formatAmount };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.skelfCopy = api;
})(typeof window !== "undefined" ? window : globalThis);
