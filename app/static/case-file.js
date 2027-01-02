/* The case file, built in the browser from the payload the page is already
 * showing. Nothing is fetched: the PDF is the same numbers the reader is looking
 * at, and an export that needs the network is an export that fails on a plane or
 * behind a court's firewall. pdf-lib is loaded on the click that asks for a file,
 * never on page load, so a visitor who never exports never downloads it.
 */
(function (global) {
  "use strict";

  const PAGE = { width: 595.28, height: 841.89 }; // A4 at 72dpi
  const MARGIN = 54;
  const BODY = 9.5;
  const SMALL = 8;

  function wrap(text, font, size, width) {
    const words = String(text || "").replace(/\s+/g, " ").trim().split(" ").filter(Boolean);
    const lines = [];
    let line = "";
    for (const word of words) {
      const next = line ? `${line} ${word}` : word;
      if (font.widthOfTextAtSize(next, size) <= width) {
        line = next;
        continue;
      }
      if (line) lines.push(line);
      line = word;
    }
    if (line) lines.push(line);
    return lines;
  }

  // A sentence that describes an order is derived from the list it describes,
  // never read back from a payload an older build wrote. A saved case is a
  // snapshot of the build that made it, and a snapshot carries claims that are
  // no longer true - this document printed both orderings on one page, in the
  // table header and again in the actions and highlights underneath it.
  const ORDERING_SENTENCE =
    "listed nearest first, by hops from the traced wallet and then by how many assets each wallet moved";
  const OLD_CLAIMS = [
    [/listed in value order, largest transfer first/gi, ORDERING_SENTENCE],
    [/listed largest first by the amount of the token this case followed/gi, ORDERING_SENTENCE],
    [/listed in value order/gi, ORDERING_SENTENCE],
    // The live saved case carries this sentence with a clause after it, not a
    // full stop, so the pattern must not require one: matching only the exact
    // sentence left the old claim printed on a page whose paragraph above it
    // already said nearest first.
    [/The value list below is in value order/gi, "The list below is nearest first"],
    [/value order and risk order answer different questions/gi, "this list and the risk ranking answer different questions"],
  ];

  // A total is a claim about what was read, so a stored total with no window is
  // finished here from the payload's coverage, on the same rule the server and
  // the page write. This renderer was the one that did not get it: the page
  // read "7 unique recipient addresses observed in the 5 blocks read" while the
  // PDF exported from the same payload read "7 unique recipient addresses
  // observed." A line that already carries a window does not match, so nothing
  // is said twice and the three surfaces cannot drift.
  function copyForRender(line, candidateCount, coverage) {
    let rendered = String(line || "");
    const total = /^(\d+) unique recipient address(?:es)? observed\.?$/i.exec(rendered.trim());
    if (total && coverage) {
      const read = Number(coverage.blocks_read_for_tokens) || 0;
      const requested = Number(coverage.blocks_requested) || 0;
      // The block range is not printed here: the payload carries no block
      // numbers this renderer can trust, and the document header already names
      // the window the case ran on.
      const qualifier = !read
        ? ""
        : requested && read < requested
          ? `in the ${read} of ${requested} blocks read`
          : `in the ${read} block${read === 1 ? "" : "s"} read`;
      if (qualifier) {
        const count = Number(total[1]);
        rendered = `${count} unique recipient address${count === 1 ? "" : "es"} observed ${qualifier}.`;
      }
    }
    for (const [claim, replacement] of OLD_CLAIMS) rendered = rendered.replace(claim, replacement);
    // The count belongs to the list, and the merge removes rows after the
    // sentence was written. Take it from the list this document prints.
    if (candidateCount != null) {
      rendered = rendered.replace(/^(\d+) dispersal candidates?\b/i, (match, shown) =>
        String(shown) === String(candidateCount) ? match : `${candidateCount} dispersal candidates`,
      );
    }
    return rendered;
  }

  // The row's own counts, taken from the features the payload carries for every
  // wallet it read, rather than from the two fields that were added to the row
  // later. A payload written before those fields existed carries a zero in both,
  // and printing the stored zero told a reader that a wallet which moved nine
  // NFTs had moved nothing.
  // One wallet, one row. A payload saved before the addresses were canonicalised
  // can name the same wallet twice in two casings, and the document then shows a
  // reader two suspects where the chain has one. The payload keeps both; the
  // document prints one and says how many it combined.
  function mergeCandidates(rows) {
    const byAddress = new Map();
    let combined = 0;
    for (const row of rows) {
      const key = String(row.address || "").toLowerCase();
      if (byAddress.has(key)) {
        combined += 1;
        continue;
      }
      byAddress.set(key, row);
    }
    return { rows: [...byAddress.values()], combined };
  }

  // The coin's own movements are read for the traced wallet only, so on those
  // chains one row counts them and the rest count tokens. A reader compares rows
  // long before reaching the warnings, so the column's own sentence says it.
  function nativeClause(payload) {
    const chain = String((payload.metadata || {}).chain || "").toLowerCase();
    // Only the chain this was checked on. Claiming it for every chain would be
    // a sentence nobody measured, which is the defect this queue is about.
    if (chain !== "tron") return "";
    return " The chain's own coin (TRX) was read for the traced wallet only, so a row for another wallet counts token transfers.";
  }

  function combinedClause(combined) {
    if (!combined) return "";
    const subject = combined === 1 ? "One row was" : `${combined} rows were`;
    return ` ${subject} combined with another that named the same wallet in a different casing.`;
  }

  function countsFromFeatures(payload) {
    const counts = new Map();
    for (const feature of payload.wallet_features || []) {
      const key = String(feature.address || "").toLowerCase();
      if (!key) continue;
      const row = counts.get(key) || { assets: new Set(), transfers: 0 };
      row.assets.add(String(feature.contract_address || feature.token_symbol || key));
      row.transfers += Number(feature.event_count || 0);
      counts.set(key, row);
    }
    return counts;
  }

  // A cell that cannot overflow its column. The address is the one value here
  // that varies in width - a checksummed address mixes wide capitals with narrow
  // digits - and measuring is the only way to know: a character count let a
  // 42-character address push the Assets value under the Transfers heading.
  function fit(value, font, size, width) {
    let rendered = String(value == null ? "" : value);
    if (font.widthOfTextAtSize(rendered, size) <= width) return rendered;
    while (rendered.length > 1 && font.widthOfTextAtSize(`${rendered}...`, size) > width) {
      rendered = rendered.slice(0, -1);
    }
    return `${rendered}...`;
  }

  function formatAmount(value) {
    const number = Number(value) || 0;
    if (number >= 1000) return number.toLocaleString("en-US", { maximumFractionDigits: 2 });
    return String(Number(number.toPrecision(6)));
  }

  async function build(payload, options = {}) {
    const { PDFDocument, StandardFonts, rgb } = global.PDFLib;
    const doc = await PDFDocument.create();
    const body = await doc.embedFont(StandardFonts.Helvetica);
    const bold = await doc.embedFont(StandardFonts.HelveticaBold);
    const meta = payload.metadata || {};
    const report = payload.report || {};
    const ink = rgb(0.09, 0.09, 0.1);
    const muted = rgb(0.42, 0.42, 0.45);
    const accent = rgb(0.72, 0.32, 0.1);

    let page = doc.addPage([PAGE.width, PAGE.height]);
    let y = PAGE.height - MARGIN;
    const width = PAGE.width - MARGIN * 2;

    const newPage = () => {
      page = doc.addPage([PAGE.width, PAGE.height]);
      y = PAGE.height - MARGIN;
    };
    const space = (needed) => {
      if (y - needed < MARGIN) newPage();
    };
    const text = (value, opts) => {
      const size = (opts && opts.size) || BODY;
      const font = (opts && opts.font) || body;
      const colour = (opts && opts.colour) || ink;
      const indent = (opts && opts.indent) || 0;
      const lines = wrap(value, font, size, width - indent);
      for (const line of lines) {
        space(size * 1.5);
        page.drawText(line, { x: MARGIN + indent, y, size, font, color: colour });
        y -= size * 1.45;
      }
    };
    const heading = (value) => {
      space(30);
      y -= 8;
      text(value, { size: 11, font: bold });
      y -= 2;
    };

    // Cover block: what this is, and what it is about.
    text(report.title || "Wallet trace", { size: 20, font: bold });
    y -= 2;
    text(`Address ${meta.target || ""}`, { size: 10, colour: muted });
    text(
      `${(meta.chain || "").toUpperCase()} - blocks ${meta.from_block} to ${meta.to_block} - depth ${meta.max_depth}` +
        ` - ${meta.graph_node_count || 0} nodes, ${meta.graph_link_count || 0} links`,
      { size: 10, colour: muted },
    );
    text(`Built by Skelf from the payload this page shows. Profile: ${meta.analysis_profile || "incident_response"}.`, {
      size: SMALL,
      colour: muted,
    });

    if (report.plain_summary) {
      heading("What happened to the money");
      text(report.plain_summary);
    }

    const merged = mergeCandidates(report.ranked_dispersal_candidates || []);
    const candidates = merged.rows;
    if (candidates.length) {
      heading("Wallets ranked for triage");
      text(
        "Nearest first: ordered by hops from the traced wallet, then by how many assets the wallet moved, " +
          "then by how many transfers. Counts, not a value - there is no price source here, so the rows do not " +
          "add different assets together." +
          combinedClause(merged.combined) + nativeClause(payload),
        {
        size: SMALL,
        colour: muted,
      });
      y -= 4;
      // No "Value" column. That number was this wallet's inflow plus outflow
      // summed across every asset - 53.4457 ETH and 84,075 USDC added to
      // 1,498,361 PEPE - which reads as dollars and is not a quantity of
      // anything. There is no price source, so the columns say what is true
      // without one: how many assets the wallet moved, and how many transfers.
      // The wallet column is wide enough for the widest 42-character address at
      // this size, so the full address is printed and no row needs an ellipsis
      // that hides which wallet it is. It was 190, which a checksummed address -
      // wide capitals mixed with narrow digits - could exceed while a lowercase
      // one fitted, so the rows that broke the layout were exactly the ones a
      // character count said were fine.
      const columns = [
        { label: "#", width: 22 },
        { label: "Wallet", width: 240 },
        { label: "Assets", width: 45 },
        { label: "Transfers", width: 55 },
        { label: "Hops", width: 40 },
      ];
      space(20);
      let x = MARGIN;
      for (const column of columns) {
        page.drawText(column.label, { x, y, size: SMALL, font: bold, color: muted });
        x += column.width;
      }
      y -= 12;
      const counted = countsFromFeatures(payload);
      let position = 0;
      for (const row of candidates) {
        space(16);
        // Numbered from the merged list, not from the stored rank: a merge
        // removes a row and the stored ranks then read 1, 2, 4, 5, which tells
        // a reader a row went missing.
        position += 1;
        const own = counted.get(String(row.address || "").toLowerCase());
        const cells = [
          String(position),
          String(row.address || ""),
          String(own ? own.assets.size : row.asset_count ?? ""),
          String(own ? own.transfers : row.transfer_count ?? ""),
          row.hops == null ? "" : String(row.hops),
        ];
        x = MARGIN;
        cells.forEach((cell, index) => {
          page.drawText(fit(cell, body, SMALL, columns[index].width - 6), {
            x,
            y,
            size: SMALL,
            font: body,
            color: ink,
          });
          x += columns[index].width;
        });
        y -= 13;
        if (row.justification) {
          text(row.justification, { size: SMALL, colour: muted, indent: 22 });
        }
      }
    }

    // The sentences describing an order are handed in, already derived from
    // this list: a stored payload from an older build carries the old claim.
    const actions = (options.actions || report.recommended_actions || []).map((line) =>
      copyForRender(line, candidates.length, payload.coverage),
    );
    if (actions.length) {
      heading("Recommended actions");
      for (const action of actions) text(`- ${action}`, { indent: 8 });
    }

    const highlights = (report.highlights || []).map((line) =>
      copyForRender(line, candidates.length, payload.coverage),
    );
    if (highlights.length) {
      heading("Highlights");
      for (const line of highlights) text(`- ${line}`, { indent: 8 });
    }

    const warnings = meta.warnings || [];
    heading("Warnings");
    if (warnings.length) for (const line of warnings) text(`- ${line}`, { indent: 8 });
    else text("No warnings for this case.", { colour: muted });

    // The section that keeps the rest honest, and the reason the file can be
    // handed to someone who will not see the page it came from.
    //
    // It used to read payload.coverage.notes, a field the payload has never had,
    // so every case file exported from the app printed "No coverage notes recorded
    // for this case." under a heading that promises to state the limits. The page
    // builds those lines in provenanceLines(); the exporter now passes them in, so
    // the file and the page say the same thing.
    heading("What this trace does not prove");
    const caveats = (options && Array.isArray(options.caveats) && options.caveats.length)
      ? options.caveats
      : (payload.coverage && Array.isArray(payload.coverage.notes) ? payload.coverage.notes : []);
    if (caveats.length) {
      for (const line of caveats) text(`- ${line}`, { indent: 8 });
    } else {
      // Nothing to declare is itself worth a sentence a person wrote. It means the
      // caller passed no limits, which is a wiring fault rather than a clean case,
      // and the reader is told that instead of being handed a missing field.
      text("No limit was recorded for this case. That is unusual: the page states the limits of every trace, so "
        + "check the case on the site before relying on this file.", { colour: muted });
    }

    const pages = doc.getPages();
    pages.forEach((each, index) => {
      each.drawText(`${index + 1} of ${pages.length}`, {
        x: PAGE.width - MARGIN - 40,
        y: MARGIN / 2,
        size: SMALL,
        font: body,
        color: muted,
      });
      each.drawText("Skelf - " + (meta.target || ""), {
        x: MARGIN,
        y: MARGIN / 2,
        size: SMALL,
        font: body,
        color: muted,
      });
    });
    doc.setTitle(`${report.title || "Wallet trace"} - ${meta.target || ""}`);
    doc.setProducer("Skelf");
    return doc.save();
  }

  global.buildCaseFilePdf = build;
  if (typeof module !== "undefined" && module.exports) module.exports = { build };
})(typeof window !== "undefined" ? window : globalThis);
