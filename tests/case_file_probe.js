// Render the download's own renderer with a stand-in for pdf-lib, so a test can
// read what the document actually prints. The stand-in measures text the way
// Helvetica does (wide capitals, narrower digits and lower case), because the
// defect this guards against was a 42-character address overflowing a column
// that a character count said it fitted.
const fs = require("fs");
const [caseFilePath, payloadPath] = process.argv.slice(2);

function glyphWidth(character) {
  if (/[A-Z]/.test(character)) return 0.667;
  if (/[a-z]/.test(character)) return 0.556;
  if (/[0-9]/.test(character)) return 0.556;
  if (character === " ") return 0.278;
  return 0.5;
}

function measure(text, size) {
  return String(text).split("").reduce((total, character) => total + glyphWidth(character) * size, 0);
}

const draws = [];
function font(name) {
  return { name, widthOfTextAtSize: (text, size) => measure(text, size) };
}

class Page {
  getSize() {
    return { width: 595.28, height: 841.89 };
  }
  drawText(text, options) {
    draws.push({
      text: String(text),
      x: options.x,
      y: options.y,
      size: options.size,
      width: measure(text, options.size),
    });
  }
  drawRectangle() {}
}

global.PDFLib = {
  PDFDocument: {
    create: async () => ({
      embedFont: async (name) => font(name),
      addPage: () => new Page(),
      getPages: () => [],
      setTitle() {},
      setProducer() {},
      save: async () => new Uint8Array([1, 2, 3]),
    }),
  },
  StandardFonts: { Helvetica: "Helvetica", HelveticaBold: "HelveticaBold" },
  rgb: () => ({}),
};

require(require("path").resolve(caseFilePath));
const payload = JSON.parse(fs.readFileSync(payloadPath, "utf8"));
Promise.resolve(globalThis.buildCaseFilePdf(payload))
  .then(() => {
    process.stdout.write(JSON.stringify(draws));
  })
  .catch((error) => {
    process.stderr.write(String(error && error.stack ? error.stack : error));
    process.exit(1);
  });
