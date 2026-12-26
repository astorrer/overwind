import * as raw from "./dng.js";

/** The JPEG at the size of the small picture. It starts two rows above the RAW. */
async function picture(jpeg, { width, height }) {
  const bitmap = await createImageBitmap(jpeg, { imageOrientation: "none", colorSpaceConversion: "none" });
  const block = raw.WIDTH / width, tall = block * height;
  if (bitmap.width !== raw.WIDTH || bitmap.height < tall + 2) return null;
  const context = new OffscreenCanvas(raw.WIDTH, tall).getContext("2d", { willReadFrequently: true });
  context.drawImage(bitmap, 0, -2);
  bitmap.close();
  const { data } = context.getImageData(0, 0, raw.WIDTH, tall), out = new Uint8Array(width * height * 4);
  for (let y = 0; y < height; y++)
    for (let x = 0; x < width; x++) {
      const sum = [0, 0, 0];
      for (let j = 0; j < block; j++)
        for (let i = 0; i < block; i++) {
          const at = ((y * block + j) * raw.WIDTH + x * block + i) * 4;
          for (let k = 0; k < 3; k++) sum[k] += data[at + k];
        }
      sum.forEach((v, k) => (out[(y * width + x) * 4 + k] = v / block / block));
    }
  return out;
}

const read = async (file) => {
  try {
    return new Uint8Array(await file.arrayBuffer());
  } catch {
    throw new Error("This file can't be read any more. Is the card still connected?");
  }
};

const tasks = {
  async look({ file, jpeg }) {
    const small = raw.shrink(raw.pixels(await read(file)));
    let plain = null, info = {};
    if (jpeg) {
      plain = await picture(jpeg, small).catch(() => null);
      // The same name is not always the same photo.
      if (plain && raw.likeness(small, plain) < 0.95) plain = null;
      if (plain) info = raw.details(await read(jpeg));
    }
    const { gray, from } = raw.grayOf(small, plain);
    return { ...small, data: raw.preview(small, gray), gray, from, info, matched: Boolean(plain) };
  },
  async make({ file, gray, info }) {
    const sensor = raw.pixels(await read(file));
    raw.cool(sensor);
    return raw.dng(sensor, file.name, gray, info);
  },
};

self.onmessage = async ({ data: { id, task, value } }) => {
  try {
    const result = await tasks[task](value);
    self.postMessage({ id, result }, [(result.data ?? result).buffer]);
  } catch (error) {
    self.postMessage({ id, error: error.message });
  }
};
