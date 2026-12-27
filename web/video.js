/* The pinned Unity videos are single-track VP8 WebMs with one frame per
 * SimpleBlock. Read EBML element lengths so payload bytes can never be
 * mistaken for block markers. Reject other layouts instead of shipping gaps. */
function* elements(bytes) {
  let pos = 0;
  function vint(id) {
    const first = bytes[pos++];
    const length = Math.clz32(first) - 23;
    if (length > (id ? 4 : 8) || pos + length - 1 > bytes.length) throw Error('Bad WebM element');
    let value = id ? first : first & (0xff >> length);
    for (let i = 1; i < length; i++) value = value * 256 + bytes[pos++];
    return value;
  }
  while (pos < bytes.length) {
    const id = vint(true), size = vint(false);
    if (size > bytes.length - pos) throw Error('Truncated WebM element');
    yield [id, bytes.subarray(pos, pos + size)];
    pos += size;
  }
}

export function* vp8Frames(bytes) {
  for (const [id, segment] of elements(bytes)) {
    if (id !== 0x18538067) continue;
    for (const [tag, cluster] of elements(segment)) {
      if (tag !== 0x1f43b675) continue;
      for (const [kind, block] of elements(cluster)) {
        if (kind !== 0xa3) continue;
        if (block.length <= 4 || block[0] !== 0x81 || (block[3] & 6)) throw Error('Unsupported WebM block');
        yield { type: block[3] & 128 ? 'key' : 'delta', data: block.subarray(4) };
      }
    }
  }
}

export function packRvid(frames) {
  if (!frames.length) throw Error('No tutorial frames');
  let offset = 8 + frames.length * 8;
  const bytes = new Uint8Array(offset + frames.reduce((n, frame) => n + frame.length, 0));
  const header = new DataView(bytes.buffer);
  bytes.set([82, 86, 73, 68]); // RVID, then little-endian count and (offset, size) pairs.
  header.setUint32(4, frames.length, true);
  frames.forEach((frame, i) => {
    if (frame[0] !== 255 || frame[1] !== 216 || frame.at(-2) !== 255 || frame.at(-1) !== 217) {
      throw Error('Expected a JPEG frame');
    }
    header.setUint32(8 + i * 8, offset, true);
    header.setUint32(12 + i * 8, frame.length, true);
    bytes.set(frame, offset);
    offset += frame.length;
  });
  return bytes;
}

export async function decodeClip(bytes, job) {
  const { width, height, frameRate, frameCount, fps, outputWidth } = job;
  const canvas = new OffscreenCanvas(outputWidth, 2 * Math.round(outputWidth * height / width / 2));
  const context = canvas.getContext('2d', { alpha: false });
  context.imageSmoothingQuality = 'high';
  const frames = [];
  let failure, wakeDecoder, submitted = 0, received = 0;
  const decoder = new VideoDecoder({
    error(error) {
      failure = error;
      wakeDecoder?.();
    },
    output(frame) {
      try {
        // Sample the constant-rate source starting at frame zero, every fifth frame at 60 -> 12 fps.
        if (received++ === Math.floor(frames.length * frameRate / fps)) {
          context.drawImage(frame, 0, 0, canvas.width, canvas.height);
          frames.push(canvas.convertToBlob({ type: 'image/jpeg', quality: 0.82 })
            .then(blob => blob.arrayBuffer()).then(buffer => new Uint8Array(buffer))
            .catch(error => { failure = error; }));
        }
      } catch (error) {
        failure = error;
      } finally {
        frame.close();
      }
    },
  });
  try {
    decoder.configure({ codec: 'vp8', codedWidth: width, codedHeight: height });
    for (const chunk of vp8Frames(bytes)) {
      // Bound the queue of full-resolution frames and the number of outstanding JPEG encodes.
      if (decoder.decodeQueueSize >= 8) {
        await new Promise(resolve => {
          wakeDecoder = resolve;
          decoder.addEventListener('dequeue', resolve, { once: true });
        });
        wakeDecoder = null;
      }
      if (failure) throw failure;
      decoder.decode(new EncodedVideoChunk({ ...chunk, timestamp: Math.round(submitted++ * 1e6 / frameRate) }));
      if (frames.length >= 4) await frames[frames.length - 4];
    }
    await decoder.flush();
    const images = await Promise.all(frames);
    if (failure) throw failure;
    if (received !== frameCount || images.length !== Math.ceil(frameCount * fps / frameRate)) {
      throw Error('Incomplete tutorial clip (' + received + '/' + frameCount + ' frames)');
    }
    return packRvid(images);
  } finally {
    if (decoder.state !== 'closed') decoder.close();
  }
}

// Read from the original mounted game, never from the already trimmed output.
// Keep only one compressed clip and a bounded set of decoder surfaces in memory.
export async function prepareVideos(py, inputs, log, decode = decodeClip) {
  const start = performance.now();
  const builder = py.globals.get('builder');
  let plan;
  try {
    plan = builder.prepare_videos(inputs, '/out');
    const jobs = plan.toJs({ dict_converter: Object.fromEntries });
    log(`Building ${jobs.length} tutorial and skill-book videos`);
    let count = 0;
    for (const job of jobs) {
      try {
        const stream = py.FS.open(job.path, 'r');
        let bytes;
        try {
          bytes = new Uint8Array(job.size);
          if (py.FS.read(stream, bytes, 0, job.size, job.offset) !== job.size) throw Error('Short video read');
        } finally {
          py.FS.close(stream);
        }
        const archive = await decode(bytes, job);
        const frames = new DataView(archive.buffer, archive.byteOffset).getUint32(4, true);
        if (frames !== Math.ceil(job.frameCount * job.fps / job.frameRate)) throw Error('Incomplete tutorial archive');
        py.FS.writeFile(job.dst, archive);
        count += frames;
      } catch (error) {
        throw Error('Cannot build ' + job.name + ': ' + error.message);
      }
    }
    const seconds = ((performance.now() - start) / 1000).toFixed(1);
    log(`Tutorial videos: ${jobs.length} clips, ${count} frames (${seconds} s)`);
  } finally {
    plan?.destroy();
    builder.destroy();
  }
}
