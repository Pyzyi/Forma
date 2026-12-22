/** Pages of a laboratory report as pictures. Everything here stays in the browser. */
import type { LabScan } from "./types";

export type Box = { x: number; y: number; w: number; h: number }; // shares of the page, 0 to 1
export type Page = { id: number; picture: ImageBitmap; box: Box };

export const MAX_PAGES = 6;
const MAX_SIDE = 2200;
const MAX_BYTES = 1_150_000;
let nextId = 0;

/** The head of a report names the person: the frame starts below it. */
const start = (): Box => ({ x: 0.03, y: 0.27, w: 0.94, h: 0.65 });

async function turned(picture: ImageBitmap, degrees: number): Promise<ImageBitmap> {
  const turns = ((Math.round(degrees / 90) % 4) + 4) % 4;
  const scale = Math.min(1, 3600 / Math.max(picture.width, picture.height)); // phones run out of memory beyond
  if (!turns && scale === 1) return picture;
  const [w, h] = [Math.round(picture.width * scale), Math.round(picture.height * scale)];
  const canvas = document.createElement("canvas");
  [canvas.width, canvas.height] = turns % 2 ? [h, w] : [w, h];
  const c = canvas.getContext("2d")!;
  c.translate(canvas.width / 2, canvas.height / 2);
  c.rotate((turns * Math.PI) / 2);
  c.drawImage(picture, -w / 2, -h / 2, w, h);
  picture.close();
  return createImageBitmap(canvas);
}

export async function open(file: Blob, rotate = 0): Promise<Page> {
  return { id: nextId++, picture: await turned(await createImageBitmap(file), rotate), box: start() };
}

/** Opens what it can, up to ``room`` pages, and says what is missing. */
export async function openAll(files: File[], room: number): Promise<{ pages: Page[]; problem: string | null }> {
  const pages: Page[] = [];
  const failed: string[] = [];
  for (const f of files.slice(0, room)) {
    try {
      pages.push(await open(f));
    } catch {
      failed.push(f.name);
    }
  }
  const problem = files.length > room ? `Höchstens ${MAX_PAGES} Seiten auf einmal, die übrigen fehlen.` : null;
  const broken = failed.length ? `Nicht lesbar: ${failed.join(", ")}. Hier gehen nur Bilder, am besten JPG oder PNG.` : null;
  return { pages, problem: [broken, problem].filter(Boolean).join(" ") || null };
}

export async function openScan(s: LabScan): Promise<Page> {
  const bytes = Uint8Array.from(atob(s.data), (c) => c.charCodeAt(0));
  return open(new Blob([bytes], { type: s.type }), s.rotate);
}

export const turn = async (p: Page): Promise<Page> => ({ ...p, picture: await turned(p.picture, 90), box: start() });

/** Only the framed part, as a fresh JPEG without place, time or device. */
export function cut({ picture, box }: Page): string {
  const [w, h] = [box.w * picture.width, box.h * picture.height];
  let scale = Math.min(1, MAX_SIDE / Math.max(w, h));
  for (let quality = 0.88; ; quality -= 0.14) {
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(20, Math.round(w * scale));
    canvas.height = Math.max(20, Math.round(h * scale));
    const c = canvas.getContext("2d")!;
    c.fillStyle = "#fff";
    c.fillRect(0, 0, canvas.width, canvas.height);
    c.drawImage(picture, box.x * picture.width, box.y * picture.height, w, h, 0, 0, canvas.width, canvas.height);
    const url = canvas.toDataURL("image/jpeg", quality);
    if (url.length * 0.75 < MAX_BYTES || quality < 0.5) return url;
    scale *= 0.9;
  }
}
