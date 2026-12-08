// Draws the PWA icons (PNG) from the same shapes as public/icon.svg, with no image
// library: a tiny supersampled rasterizer and PNG encoder. Run once after changing
// the logo:  node scripts/make-icons.mjs   (writes public/icon-192.png, icon-512.png,
// icon-maskable-512.png)
import { writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { deflateSync } from "node:zlib";

const pub = path.join(path.dirname(fileURLToPath(import.meta.url)), "../public");
const NAVY = [0x1f, 0x3b, 0x73];
const WHITE = [255, 255, 255];
const FOLD = [0xc7, 0xd2, 0xfe];

// shapes in the 64×64 logo space (public/icon.svg)
const inRoundRect = (x, y, x0, y0, x1, y1, r) => {
  if (x < x0 || x > x1 || y < y0 || y > y1) return false;
  const cx = Math.min(Math.max(x, x0 + r), x1 - r);
  const cy = Math.min(Math.max(y, y0 + r), y1 - r);
  return (x - cx) ** 2 + (y - cy) ** 2 <= r * r;
};
const inDoc = (x, y) => inRoundRect(x, y, 16, 20, 46, 46, 2) && !(x > 38 && y < 28 && x - 38 > y - 20);
const inFold = (x, y) => x >= 38 && y <= 28 && x - 38 <= y - 20;
const nearSegment = (x, y, ax, ay, bx, by, w) => {
  const t = Math.max(0, Math.min(1, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2)));
  return (x - ax - t * (bx - ax)) ** 2 + (y - ay - t * (by - ay)) ** 2 <= (w / 2) ** 2;
};

/** Colour at a logo-space point, or null outside the icon. */
function logo(x, y, fullBleed) {
  if (!fullBleed && !inRoundRect(x, y, 0, 0, 64, 64, 14)) return null;
  if (nearSegment(x, y, 22, 34, 38, 34, 3) || nearSegment(x, y, 22, 40, 32, 40, 3)) return NAVY;
  if (inFold(x, y)) return FOLD;
  if (inDoc(x, y)) return WHITE;
  return NAVY;
}

function render(size, { maskable = false } = {}) {
  const SS = 4;
  const px = Buffer.alloc(size * size * 4);
  // maskable icons keep the artwork inside the central 80% safe zone
  const scale = maskable ? 0.8 : 1;
  for (let j = 0; j < size; j++) {
    for (let i = 0; i < size; i++) {
      let r = 0, g = 0, b = 0, a = 0;
      for (let sy = 0; sy < SS; sy++) {
        for (let sx = 0; sx < SS; sx++) {
          const u = ((i + (sx + 0.5) / SS) / size - 0.5) / scale + 0.5;
          const v = ((j + (sy + 0.5) / SS) / size - 0.5) / scale + 0.5;
          const c = maskable && (u < 0 || u > 1 || v < 0 || v > 1) ? NAVY : logo(u * 64, v * 64, maskable);
          if (!c) continue;
          r += c[0];
          g += c[1];
          b += c[2];
          a += 255;
        }
      }
      const n = SS * SS;
      const k = (j * size + i) * 4;
      const cov = a / 255;
      px[k] = cov ? Math.round(r / cov) : 0;
      px[k + 1] = cov ? Math.round(g / cov) : 0;
      px[k + 2] = cov ? Math.round(b / cov) : 0;
      px[k + 3] = Math.round(a / n);
    }
  }
  return png(size, size, px);
}

const CRC = new Uint32Array(256).map((_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
function crc32(buf) {
  let c = 0xffffffff;
  for (const b of buf) c = CRC[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function chunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length);
  const td = Buffer.concat([Buffer.from(type, "ascii"), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(td));
  return Buffer.concat([len, td, crc]);
}
function png(w, h, rgba) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0);
  ihdr.writeUInt32BE(h, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  const raw = Buffer.alloc((w * 4 + 1) * h);
  for (let y = 0; y < h; y++) rgba.copy(raw, y * (w * 4 + 1) + 1, y * w * 4, (y + 1) * w * 4);
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", ihdr),
    chunk("IDAT", deflateSync(raw, { level: 9 })),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

writeFileSync(path.join(pub, "icon-192.png"), render(192));
writeFileSync(path.join(pub, "icon-512.png"), render(512));
writeFileSync(path.join(pub, "icon-maskable-512.png"), render(512, { maskable: true }));
console.log("icons written to public/");
