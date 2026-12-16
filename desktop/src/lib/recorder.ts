/**
 * Microphone capture that encodes WAV in the browser.
 *
 * Why not MediaRecorder: it yields webm/opus, which the server would need a decoder
 * for. Recording raw PCM and writing a 16 kHz mono WAV header keeps the server free
 * of media dependencies and feeds the speech model exactly the format it wants.
 */

const TARGET_RATE = 16_000;

export type LevelListener = (level: number) => void;

export class WavRecorder {
  private context: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private processor: ScriptProcessorNode | null = null;
  private sink: GainNode | null = null;
  private chunks: Float32Array[] = [];
  private recording = false;
  private startedAt = 0;
  private onLevel: LevelListener | null = null;

  get isRecording(): boolean {
    return this.recording;
  }

  get durationMs(): number {
    return this.startedAt ? performance.now() - this.startedAt : 0;
  }

  async start(onLevel?: LevelListener): Promise<void> {
    if (this.recording) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("this environment has no microphone access (getUserMedia)");
    }
    this.onLevel = onLevel ?? null;
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    const Context = window.AudioContext ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    this.context = new Context();
    this.source = this.context.createMediaStreamSource(this.stream);
    this.processor = this.context.createScriptProcessor(4096, 1, 1);
    this.sink = this.context.createGain();
    this.sink.gain.value = 0; // silent: we only need the graph to be pulled

    this.chunks = [];
    this.processor.onaudioprocess = (event) => {
      if (!this.recording) return;
      const data = event.inputBuffer.getChannelData(0);
      this.chunks.push(new Float32Array(data));
      if (this.onLevel) {
        let sum = 0;
        for (let i = 0; i < data.length; i += 4) sum += data[i] * data[i];
        this.onLevel(Math.min(1, Math.sqrt(sum / (data.length / 4)) * 6));
      }
    };

    this.source.connect(this.processor);
    this.processor.connect(this.sink);
    this.sink.connect(this.context.destination);
    this.recording = true;
    this.startedAt = performance.now();
  }

  /** Stop and return a 16 kHz mono WAV blob. */
  async stop(): Promise<Blob> {
    if (!this.recording) throw new Error("recorder is not running");
    this.recording = false;
    const sampleRate = this.context?.sampleRate ?? 48_000;
    const chunks = this.chunks;

    this.teardown();
    this.onLevel?.(0);

    const pcm = concat(chunks);
    if (pcm.length === 0) throw new Error("no audio was captured");
    const downsampled = downsample(pcm, sampleRate, TARGET_RATE);
    return new Blob([encodeWav(downsampled, TARGET_RATE)], { type: "audio/wav" });
  }

  cancel(): void {
    this.recording = false;
    this.chunks = [];
    this.teardown();
    this.onLevel?.(0);
  }

  private teardown(): void {
    try {
      this.processor?.disconnect();
      this.source?.disconnect();
      this.sink?.disconnect();
    } catch {
      /* already gone */
    }
    if (this.processor) this.processor.onaudioprocess = null;
    this.stream?.getTracks().forEach((track) => track.stop());
    void this.context?.close().catch(() => undefined);
    this.context = null;
    this.stream = null;
    this.source = null;
    this.processor = null;
    this.sink = null;
    this.chunks = [];
    this.startedAt = 0;
  }
}

function concat(chunks: Float32Array[]): Float32Array {
  const total = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
  const out = new Float32Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    out.set(chunk, offset);
    offset += chunk.length;
  }
  return out;
}

function downsample(input: Float32Array, from: number, to: number): Float32Array {
  if (to >= from) return input;
  const ratio = from / to;
  const length = Math.floor(input.length / ratio);
  const out = new Float32Array(length);
  for (let i = 0; i < length; i += 1) {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j += 1) sum += input[j];
    out[i] = end > start ? sum / (end - start) : 0;
  }
  return out;
}

function encodeWav(samples: Float32Array, sampleRate: number): ArrayBuffer {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const writeText = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i));
  };
  writeText(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  writeText(8, "WAVE");
  writeText(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeText(36, "data");
  view.setUint32(40, samples.length * 2, true);
  let offset = 44;
  for (let i = 0; i < samples.length; i += 1) {
    const clamped = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
    offset += 2;
  }
  return buffer;
}