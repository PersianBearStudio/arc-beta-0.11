/**
 * Voice chat controller.
 *
 * The microphone is streamed as 16 kHz mono PCM over `/ws/voice` to the native
 * core, where TinyASR transcribes it live and its end-of-turn head decides when
 * an utterance is complete. Replies are spoken sentence by sentence by the
 * local tiny-ava voices (`/api/voice/speak` → raw PCM) and scheduled back to back
 * on one Web Audio graph, so sentences flow without gaps. While a turn runs,
 * the narrator reads a short progress line every so often —
 * what A.R.C is doing now and what it just finished — so long tasks never go
 * silent. While A.R.C speaks the microphone is not forwarded to the recognizer
 * (no self-transcription); talking over it above the barge-in threshold flushes
 * the pre-roll buffer and the recognizer starts listening from the first syllable.
 */
import { useEffect, useState } from "react";
import { API, WS_URL } from "./api";
import {
  doneLine,
  needsInputLine,
  startLine,
  stillToolLine,
  thinkingLine,
  toolPhrase,
  type StepPhrase,
} from "./narration";

export type VoicePhase = "off" | "connecting" | "listening" | "hearing" | "thinking" | "speaking";

export interface VoiceStep {
  id: number;
  text: string;
  state: "running" | "done" | "failed";
}

export interface VoiceChatState {
  active: boolean;
  handsFree: boolean;
  phase: VoicePhase;
  /** Live transcript of the utterance being spoken right now. */
  partial: string;
  /** Microphone level 0..1. */
  level: number;
  /** Playback level 0..1 of the synthesized voice. */
  outLevel: number;
  error: string | null;
  lang: "fa" | "en";
  voice: string;
  /** Speaking speed in percent (100 = natural). */
  rate: number;
  speaking: boolean;
  lastHeard: string;
  downloading: { file: string; percent: number } | null;
  ready: boolean;
  ttsFailed: boolean;
  /** What A.R.C is doing right now, as read out while it works. */
  step: string;
  /** Recent work steps for the live work strip in the voice room. */
  steps: VoiceStep[];
  /** True while a tool call is running. */
  working: boolean;
}

type Listener = (state: VoiceChatState) => void;
type QueueItem = { text: string; kind: "answer" | "narration" };

const BARGE_IN_LEVEL = 0.24;
const BARGE_IN_MS = 320;
const MAX_CHUNK_CHARS = 240;
const LEVEL_INTERVAL_MS = 55;
const PRE_ROLL_FRAMES = 5;
/** Silence after the request before the first progress line is read out. */
const THINK_MS = 7000;
/** Never speak more than one progress line in this window. */
const MIN_GAP_MS = 15000;
/** Gap before repeating that a long step is still running. */
const STILL_MS = 20000;
const TICK_MS = 500;
const STEP_LIMIT = 5;

export function defaultVoiceFor(lang: string): string {
  return lang === "en" ? "en-maya" : "fa-arash";
}

/** A path is read by its name only: «فایل arc-check»، not «دی کولون بک‌اسلش…». */
function spokenPath(match: string): string {
  const trimmed = match.replace(/[.,;:!?)]+$/, "");
  const trailing = match.slice(trimmed.length);
  const parts = trimmed.split(/[\\/]+/).filter(Boolean);
  let name = parts[parts.length - 1] || trimmed;
  name = name.replace(/\.[A-Za-z0-9]{1,8}$/, "") || name;
  name = name.replace(/_+/g, " ");
  return name + trailing;
}

/** Strip markdown and code so the voice reads prose, not syntax. */
export function cleanForSpeech(text: string): string {
  let value = text;
  value = value.replace(/```[\s\S]*?```/g, " ");
  value = value.replace(/`([^`]*)`/g, "$1");
  value = value.replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1");
  value = value.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1");
  value = value.replace(/https?:\/\/\S+/g, " ");
  value = value.replace(/(?:[A-Za-z]:\\|\\\\)[^\s`"'<>|]+/g, spokenPath);
  value = value.replace(/\/(?:[\w.-]+\/)+[\w.-]+/g, spokenPath);
  value = value.replace(/^\s{0,3}#{1,6}\s+/gm, "");
  value = value.replace(/^\s*[-*+]\s+/gm, "");
  value = value.replace(/^\s*\d+[.)]\s+/gm, "");
  value = value.replace(/[*_~>|#]+/g, " ");
  value = value.replace(/\s+/g, " ").trim();
  return value;
}

/**
 * Split complete sentences off the front of a streamed answer. Returns the
 * sentences that are ready to speak and the unfinished tail.
 */
export function splitSpeech(text: string): { chunks: string[]; rest: string } {
  const chunks: string[] = [];
  let start = 0;
  let index = 0;
  while (index < text.length) {
    const ch = text[index];
    if (/[.!?؟…\n]/.test(ch)) {
      let end = index + 1;
      while (end < text.length && /[.!?؟…"'»)\]]/.test(text[end])) end += 1;
      if (end >= text.length) break;
      if (/\s/.test(text[end])) {
        const piece = text.slice(start, end).trim();
        if (piece) chunks.push(piece);
        start = end;
        index = end;
        continue;
      }
    }
    index += 1;
  }
  let rest = text.slice(start);
  while (rest.length > MAX_CHUNK_CHARS * 1.4) {
    const comma = rest.lastIndexOf("،", MAX_CHUNK_CHARS);
    const space = rest.lastIndexOf(" ", MAX_CHUNK_CHARS);
    const cut = Math.max(comma, space);
    const at = cut > 60 ? cut + 1 : MAX_CHUNK_CHARS;
    const piece = rest.slice(0, at).trim();
    if (piece) chunks.push(piece);
    rest = rest.slice(at);
  }
  return { chunks, rest };
}

/**
 * The opening clause of a still-streaming sentence: a comma (or Persian comma /
 * semicolon) followed by whitespace, before any sentence end arrives.
 */
function firstClause(text: string): { piece: string; end: number } | null {
  const limit = Math.min(text.length, 120);
  for (let index = 18; index < limit; index += 1) {
    const ch = text[index];
    if (/[.!?؟…\n]/.test(ch)) return null;
    if ((ch === "،" || ch === "," || ch === "؛" || ch === ";") && (index + 1 >= text.length || /\s/.test(text[index + 1]))) {
      return { piece: text.slice(0, index + 1).trim(), end: index + 1 };
    }
  }
  return null;
}

function toInt16(value: number): number {
  const clamped = Math.max(-1, Math.min(1, value));
  return Math.round(clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff);
}

/** Microphone capture: 16 kHz mono PCM frames plus a smoothed level meter. */
class MicCapture {
  private context: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private processor: ScriptProcessorNode | null = null;
  private sink: GainNode | null = null;
  private running = false;
  private ratio = 1;

  constructor(
    private readonly onFrame: (pcm: Int16Array) => void,
    private readonly onLevel: (level: number) => void,
  ) {}

  async start(): Promise<void> {
    if (this.running) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("this environment has no microphone access (getUserMedia)");
    }
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    const Context =
      window.AudioContext ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    this.context = new Context();
    const rate = this.context.sampleRate || 48_000;
    this.ratio = rate / 16_000;
    this.source = this.context.createMediaStreamSource(this.stream);
    this.processor = this.context.createScriptProcessor(4096, 1, 1);
    this.sink = this.context.createGain();
    this.sink.gain.value = 0;
    this.processor.onaudioprocess = (event) => {
      if (!this.running) return;
      const input = event.inputBuffer.getChannelData(0);
      let sum = 0;
      let count = 0;
      for (let i = 0; i < input.length; i += 4) {
        sum += input[i] * input[i];
        count += 1;
      }
      this.onLevel(Math.min(1, Math.sqrt(sum / Math.max(1, count)) * 6));
      this.onFrame(this.downsample(input));
    };
    this.source.connect(this.processor);
    this.processor.connect(this.sink);
    this.sink.connect(this.context.destination);
    this.running = true;
  }

  private downsample(input: Float32Array): Int16Array {
    const ratio = this.ratio;
    if (ratio <= 1) {
      const out = new Int16Array(input.length);
      for (let i = 0; i < input.length; i += 1) out[i] = toInt16(input[i]);
      return out;
    }
    const length = Math.floor(input.length / ratio);
    const out = new Int16Array(length);
    for (let i = 0; i < length; i += 1) {
      const start = Math.floor(i * ratio);
      const end = Math.min(input.length, Math.floor((i + 1) * ratio));
      let sum = 0;
      for (let j = start; j < end; j += 1) sum += input[j];
      out[i] = toInt16(end > start ? sum / (end - start) : 0);
    }
    return out;
  }

  stop(): void {
    this.running = false;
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
    this.onLevel(0);
  }
}

/** Gapless Web Audio player for raw PCM16 chunks, with an output level meter. */
class Playback {
  private context: AudioContext | null = null;
  private gain: GainNode | null = null;
  private analyser: AnalyserNode | null = null;
  private sources = new Set<AudioBufferSourceNode>();
  private nextStart = 0;
  private meterData: Uint8Array | null = null;
  private meterTimer: number | undefined;
  private sink: (level: number) => void = () => undefined;

  setLevelSink(sink: (level: number) => void): void {
    this.sink = sink;
  }

  private ensure(): AudioContext | null {
    if (this.context) return this.context;
    const Context =
      window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Context) return null;
    try {
      this.context = new Context();
      this.gain = this.context.createGain();
      this.gain.gain.value = 1;
      this.analyser = this.context.createAnalyser();
      this.analyser.fftSize = 256;
      this.analyser.smoothingTimeConstant = 0.55;
      this.gain.connect(this.analyser);
      this.analyser.connect(this.context.destination);
      this.meterData = new Uint8Array(this.analyser.fftSize);
    } catch {
      this.context = null;
    }
    return this.context;
  }

  resume(): void {
    const context = this.ensure();
    if (context && context.state === "suspended") void context.resume().catch(() => undefined);
  }

  get pendingSeconds(): number {
    const context = this.context;
    if (!context) return 0;
    return Math.max(0, this.nextStart - context.currentTime);
  }

  /** Schedule one PCM16 mono chunk right after the previous one. */
  enqueue(pcm: Int16Array, sampleRate: number): void {
    const context = this.ensure();
    if (!context || pcm.length === 0) return;
    if (context.state === "suspended") void context.resume().catch(() => undefined);
    const rate = Math.max(8_000, Math.min(96_000, sampleRate || 22_050));
    const buffer = context.createBuffer(1, pcm.length, rate);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < pcm.length; i += 1) channel[i] = pcm[i] / 32768;
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(this.gain as GainNode);
    const startAt = Math.max(context.currentTime + 0.02, this.nextStart);
    source.start(startAt);
    this.nextStart = startAt + buffer.duration;
    this.sources.add(source);
    source.onended = () => {
      this.sources.delete(source);
    };
    this.startMeter();
  }

  private startMeter(): void {
    if (this.meterTimer !== undefined) return;
    const tick = () => {
      const analyser = this.analyser;
      const data = this.meterData;
      if (!analyser || !data) {
        this.stopMeter();
        return;
      }
      analyser.getByteTimeDomainData(data as unknown as Uint8Array<ArrayBuffer>);
      let sum = 0;
      for (let i = 0; i < data.length; i += 1) {
        const value = (data[i] - 128) / 128;
        sum += value * value;
      }
      this.sink(Math.min(1, Math.sqrt(sum / data.length) * 3.4));
      if (this.sources.size === 0) {
        this.stopMeter();
      } else {
        this.meterTimer = window.setTimeout(tick, 55);
      }
    };
    this.meterTimer = window.setTimeout(tick, 55);
  }

  private stopMeter(): void {
    window.clearTimeout(this.meterTimer);
    this.meterTimer = undefined;
    this.sink(0);
  }

  stop(): void {
    for (const source of this.sources) {
      try {
        source.onended = null;
        source.stop();
        source.disconnect();
      } catch {
        /* already stopped */
      }
    }
    this.sources.clear();
    this.nextStart = 0;
    this.stopMeter();
  }
}

export interface VoiceHandlers {
  /** True while an agent turn is already running. */
  isBusy: () => boolean;
  /** A finished utterance, ready to be sent as a chat turn. */
  onUtterance: (text: string) => void;
  /** Whether progress should be spoken aloud right now. */
  shouldNarrate?: () => boolean;
}

class VoiceChat {
  private state: VoiceChatState = {
    active: false,
    handsFree: false,
    phase: "off",
    partial: "",
    level: 0,
    outLevel: 0,
    error: null,
    lang: "fa",
    voice: "fa-arash",
    rate: 100,
    speaking: false,
    lastHeard: "",
    downloading: null,
    ready: false,
    ttsFailed: false,
    step: "",
    steps: [],
    working: false,
  };
  private listeners = new Set<Listener>();
  private ws: WebSocket | null = null;
  private mic: MicCapture | null = null;
  private handlers: VoiceHandlers | null = null;
  private playback = new Playback();
  private queue: QueueItem[] = [];
  private speaking = false;
  private ttsToken = 0;
  private segmentText = "";
  private spokenIndex = 0;
  private finishedText = "";
  private pendingUtterance: string | null = null;
  private preRoll: Int16Array[] = [];
  private bargeSince = 0;
  private levelStamp = 0;
  private outLevelStamp = 0;
  private stoppedByUser = false;
  private reconnectAttempts = 0;
  private reconnectTimer: number | undefined;
  // -- work narrator ---------------------------------------------------------
  private turnActive = false;
  private answerStarted = false;
  private narrationMuted = false;
  private waitingInput = false;
  private lastDone = "";
  private currentTool: { name: string; phrase: StepPhrase; mentioned: boolean } | null = null;
  private pendingDone: string | null = null;
  private lastSpokenAt = 0;
  private turnStartedAt = 0;
  private thinkingAnnounced = false;
  private stepSeq = 0;
  private activeStepId = 0;
  private tickTimer: number | undefined;

  constructor() {
    this.playback.setLevelSink((level) => {
      const now = performance.now();
      if (now - this.outLevelStamp >= 55 || level === 0) {
        this.outLevelStamp = now;
        if (this.state.outLevel !== level) this.update({ outLevel: level });
      }
    });
  }

  getState(): VoiceChatState {
    return this.state;
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  setHandlers(handlers: VoiceHandlers): void {
    this.handlers = handlers;
  }

  private update(patch: Partial<VoiceChatState>): void {
    this.state = { ...this.state, ...patch };
    for (const listener of this.listeners) listener(this.state);
  }

  setConfig(config: { lang?: "fa" | "en"; voice?: string; rate?: number }): void {
    const lang = config.lang ?? this.state.lang;
    const voice = config.voice ?? this.state.voice;
    const rate = config.rate ?? this.state.rate;
    const langChanged = lang !== this.state.lang;
    this.update({ lang, voice, rate });
    if (langChanged && this.state.active) {
      const handsFree = this.state.handsFree;
      void this.restart(handsFree);
    }
  }

  async start(options: { handsFree?: boolean; lang?: "fa" | "en"; voice?: string } = {}): Promise<void> {
    if (options.lang) this.state.lang = options.lang;
    if (options.voice) this.state.voice = options.voice;
    const handsFree = options.handsFree ?? this.state.handsFree;
    if (this.state.active) {
      this.update({ handsFree });
      return;
    }
    this.playback.resume();
    this.stoppedByUser = false;
    this.reconnectAttempts = 0;
    this.pendingUtterance = null;
    this.preRoll = [];
    this.resetStream();
    this.update({
      active: true,
      handsFree,
      phase: "connecting",
      partial: "",
      error: null,
      downloading: null,
      lastHeard: "",
      ttsFailed: false,
      outLevel: 0,
    });
    try {
      await this.openStream();
    } catch (error) {
      this.fail(error instanceof Error ? error.message : String(error));
    }
  }

  private async restart(handsFree: boolean): Promise<void> {
    this.stopCapture();
    this.update({ active: true, handsFree, phase: "connecting", partial: "", error: null, downloading: null });
    try {
      await this.openStream();
    } catch (error) {
      this.fail(error instanceof Error ? error.message : String(error));
    }
  }

  private async openStream(): Promise<void> {
    const lang = this.state.lang;
    const socket = new WebSocket(`${WS_URL}/voice?lang=${encodeURIComponent(lang)}`);
    socket.binaryType = "arraybuffer";
    this.ws = socket;
    socket.onmessage = (message: MessageEvent<string>) => {
      if (this.ws !== socket) return;
      let payload: any;
      try {
        payload = JSON.parse(message.data);
      } catch {
        return;
      }
      this.handleServerMessage(payload);
    };
    socket.onerror = () => {
      if (this.ws === socket && this.state.active) this.update({ error: "voice connection error" });
    };
    socket.onclose = () => {
      if (this.ws !== socket) return;
      this.ws = null;
      if (this.stoppedByUser || !this.state.active) return;
      if (this.reconnectAttempts < 3) {
        this.reconnectAttempts += 1;
        window.clearTimeout(this.reconnectTimer);
        this.reconnectTimer = window.setTimeout(() => {
          if (!this.state.active || this.stoppedByUser) return;
          this.update({ phase: "connecting" });
          void this.openStream().catch((error) => this.fail(String(error)));
        }, 600);
      } else {
        this.fail("the voice connection closed");
      }
    };
    await new Promise<void>((resolve, reject) => {
      const timer = window.setTimeout(() => reject(new Error("the voice channel did not answer")), 8000);
      socket.onopen = () => {
        window.clearTimeout(timer);
        resolve();
      };
      socket.addEventListener("error", () => {
        window.clearTimeout(timer);
        reject(new Error("the voice channel could not be opened"));
      });
    });
  }

  private handleServerMessage(payload: any): void {
    switch (payload?.type) {
      case "status": {
        if (payload.phase === "downloading") {
          this.update({
            phase: "connecting",
            downloading: {
              file: String(payload.file || ""),
              percent: Number(payload.percent || 0),
            },
          });
        } else {
          this.update({ phase: "connecting", downloading: null });
        }
        break;
      }
      case "ready": {
        this.reconnectAttempts = 0;
        this.update({ ready: true, downloading: null, phase: "listening", error: null });
        void this.startMic();
        break;
      }
      case "partial": {
        const text = String(payload.text || "");
        if (!this.state.active) break;
        if (this.speaking) break;
        const phase = this.state.phase === "speaking" || this.state.phase === "thinking" ? this.state.phase : text ? "hearing" : "listening";
        this.update({ partial: text, phase });
        break;
      }
      case "commit": {
        if (!this.state.active || this.speaking) break;
        this.update({ partial: String(payload.text || "") });
        break;
      }
      case "final": {
        const text = String(payload.text || "").trim();
        this.handleFinal(text);
        break;
      }
      case "reset": {
        this.update({ partial: "" });
        break;
      }
      case "error": {
        this.fail(String(payload.message || "voice error"));
        break;
      }
      default:
        break;
    }
  }

  private async startMic(): Promise<void> {
    if (this.mic) return;
    try {
      const mic = new MicCapture(
        (pcm) => this.sendPcm(pcm),
        (level) => this.handleLevel(level),
      );
      this.mic = mic;
      await mic.start();
    } catch (error) {
      this.mic = null;
      this.fail(
        error instanceof Error && error.name === "NotAllowedError"
          ? "microphone permission was denied"
          : error instanceof Error
            ? error.message
            : String(error),
      );
    }
  }

  private sendPcm(pcm: Int16Array): void {
    if (pcm.length === 0) return;
    if (this.speaking || this.playback.pendingSeconds > 0.01) {
      // While A.R.C is speaking the mic only feeds barge-in detection and a
      // short pre-roll, so its own voice never reaches the recognizer.
      this.preRoll.push(pcm);
      if (this.preRoll.length > PRE_ROLL_FRAMES) this.preRoll.shift();
      return;
    }
    const socket = this.ws;
    if (!socket || socket.readyState !== WebSocket.OPEN) return;
    socket.send(pcm.buffer.slice(pcm.byteOffset, pcm.byteOffset + pcm.byteLength));
  }

  private handleLevel(level: number): void {
    const now = performance.now();
    if (now - this.levelStamp >= LEVEL_INTERVAL_MS) {
      this.levelStamp = now;
      this.update({ level });
    }
    const playing = this.speaking || this.playback.pendingSeconds > 0.01;
    if (playing) {
      if (level > BARGE_IN_LEVEL) {
        if (this.bargeSince === 0) this.bargeSince = now;
        if (now - this.bargeSince >= BARGE_IN_MS) this.bargeIn();
      } else {
        this.bargeSince = 0;
      }
    } else {
      this.bargeSince = 0;
    }
  }

  private bargeIn(): void {
    this.bargeSince = 0;
    this.stopSpeaking();
    this.pendingDone = null;
    this.lastSpokenAt = performance.now();
    const socket = this.ws;
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: "reset" }));
    }
    const frames = this.preRoll;
    this.preRoll = [];
    for (const frame of frames) {
      const live = this.ws;
      if (live && live.readyState === WebSocket.OPEN) {
        live.send(frame.buffer.slice(frame.byteOffset, frame.byteOffset + frame.byteLength));
      }
    }
    if (this.state.active) this.update({ phase: "hearing" });
  }

  private handleFinal(text: string): void {
    const handsFree = this.state.handsFree;
    this.update({ partial: "", lastHeard: text });
    if (text) this.deliver(text);
    if (!handsFree) {
      // Push-to-talk: one utterance per tap, the reply is spoken by the store.
      this.stop();
    } else {
      this.update({ phase: "thinking" });
    }
  }

  private deliver(text: string): void {
    const handlers = this.handlers;
    if (!handlers) return;
    if (handlers.isBusy()) {
      this.pendingUtterance = text;
      this.update({ phase: "thinking" });
      return;
    }
    handlers.onUtterance(text);
    this.update({ phase: "thinking" });
  }

  /** Called by the store when an agent turn finished: flush queued speech. */
  notifyTurnFinished(): void {
    this.endTurn();
    const pending = this.pendingUtterance;
    this.pendingUtterance = null;
    if (pending) {
      this.deliver(pending);
      return;
    }
    if (this.state.active && this.state.handsFree && !this.speaking && this.state.phase === "thinking") {
      this.update({ phase: "listening" });
    }
  }

  // -- work narrator -------------------------------------------------------

  /** Whether the narrator is allowed to speak right now (voice chat or spoken replies). */
  narrationAllowed(): boolean {
    return Boolean(this.handlers?.shouldNarrate?.());
  }

  private shouldNarrateNow(): boolean {
    return this.turnActive && !this.answerStarted && !this.narrationMuted && !this.waitingInput && this.narrationAllowed();
  }

  /** A turn started: arm the narrator that keeps the voice alive while A.R.C works. */
  beginTurn(): void {
    if (!this.narrationAllowed()) return;
    this.turnActive = true;
    this.answerStarted = false;
    this.narrationMuted = false;
    this.waitingInput = false;
    this.thinkingAnnounced = false;
    this.lastDone = "";
    this.currentTool = null;
    this.pendingDone = null;
    this.lastSpokenAt = 0;
    this.turnStartedAt = performance.now();
    this.update({ step: "", steps: [], working: false });
    this.startTick();
  }

  private endTurn(): void {
    this.turnActive = false;
    this.answerStarted = false;
    this.waitingInput = false;
    this.currentTool = null;
    this.pendingDone = null;
    this.stopTick();
    if (this.state.step || this.state.working) this.update({ step: "", working: false });
  }

  private startTick(): void {
    if (this.tickTimer !== undefined) return;
    this.tickTimer = window.setInterval(() => this.tick(), TICK_MS);
  }

  private stopTick(): void {
    if (this.tickTimer !== undefined) {
      window.clearInterval(this.tickTimer);
      this.tickTimer = undefined;
    }
  }

  /**
   * Sparse progress narration: at most one short line per MIN_GAP_MS, and only
   * after THINK_MS of silence — quick turns stay silent and the final answer
   * speaks for itself.
   */
  private tick(): void {
    if (!this.turnActive || this.answerStarted) return;
    if (!this.shouldNarrateNow()) return;
    if (this.state.phase === "hearing" || this.state.partial) return;
    const now = performance.now();
    const lang = this.state.lang;
    const sinceStart = now - this.turnStartedAt;
    const sinceLine = this.lastSpokenAt > 0 ? now - this.lastSpokenAt : sinceStart;
    const canSpeak = sinceStart >= THINK_MS && (this.lastSpokenAt === 0 || sinceLine >= MIN_GAP_MS);
    const tool = this.currentTool;
    if (tool) {
      if (!tool.mentioned) {
        if (!canSpeak) return;
        tool.mentioned = true;
        this.thinkingAnnounced = true;
        const line = startLine(tool.phrase, this.lastDone, lang);
        this.lastDone = "";
        this.sayNarration(line);
        return;
      }
      if (sinceLine >= STILL_MS) this.sayNarration(stillToolLine(tool.phrase, lang));
      return;
    }
    if (this.pendingDone) {
      if (!canSpeak) return;
      const line = this.pendingDone;
      this.pendingDone = null;
      this.lastDone = "";
      this.thinkingAnnounced = true;
      this.sayNarration(line);
      return;
    }
    if (!this.thinkingAnnounced) {
      if (!canSpeak) return;
      this.thinkingAnnounced = true;
      this.sayNarration(thinkingLine(lang, false, false));
      return;
    }
    if (sinceLine >= STILL_MS) {
      this.sayNarration(thinkingLine(lang, true, Boolean(this.lastDone)));
      this.lastDone = "";
    }
  }

  /** A tool call started: record the step; the tick decides if and when to speak it. */
  toolStarted(tool: string, args: Record<string, unknown>): void {
    if (!this.turnActive) return;
    const phrase = toolPhrase(tool, args || {}, this.state.lang);
    if (!phrase) return;
    this.pendingDone = null;
    this.waitingInput = false;
    const id = ++this.stepSeq;
    this.activeStepId = id;
    const step: VoiceStep = { id, text: phrase.busy, state: "running" };
    const steps: VoiceStep[] = [...this.state.steps, step].slice(-STEP_LIMIT);
    this.currentTool = { name: tool, phrase, mentioned: false };
    this.update({ steps, working: true, step: `${phrase.doing}.` });
  }

  /** A tool call finished: mark the step and remember what to say if the pause drags on. */
  toolFinished(tool: string, ok: boolean): void {
    if (!this.turnActive) return;
    const toolState = this.currentTool;
    if (!toolState || toolState.name !== tool) return;
    const lang = this.state.lang;
    const steps: VoiceStep[] = this.state.steps.map((step) =>
      step.id === this.activeStepId
        ? { ...step, state: (ok ? "done" : "failed") as VoiceStep["state"], text: ok ? toolState.phrase.done : toolState.phrase.busy }
        : step,
    );
    this.currentTool = null;
    this.lastDone = ok ? toolState.phrase.done : "";
    const text = doneLine(toolState.phrase, ok, lang);
    this.pendingDone = text;
    this.update({ steps, working: false, step: text });
  }

  /** The turn needs the user (approval or a question): say so right away, then stay quiet. */
  notifyNeedsInput(kind: "approval" | "question"): void {
    if (!this.turnActive) return;
    this.waitingInput = true;
    this.currentTool = null;
    this.pendingDone = null;
    const text = needsInputLine(kind, this.state.lang);
    this.update({ working: false, step: text });
    this.sayNarration(text);
  }

  /** Streamed answer text began: stop narrating and let the answer take over. */
  answerArrived(): void {
    if (!this.turnActive || this.answerStarted) return;
    this.answerStarted = true;
    this.waitingInput = false;
    this.pendingDone = null;
    this.queue = this.queue.filter((item) => item.kind !== "narration");
    this.update({ step: "", working: false });
  }

  /** Speak-replies or the narration switch changed: drop narration if it is no longer wanted. */
  refreshNarration(): void {
    if (this.narrationAllowed()) return;
    this.pendingDone = null;
    this.queue = this.queue.filter((item) => item.kind !== "narration");
    if (this.state.step) this.update({ step: "" });
  }

  private sayNarration(text: string): void {
    const cleaned = cleanForSpeech(text);
    if (!cleaned) return;
    this.update({ step: cleaned });
    if (!this.shouldNarrateNow()) return;
    this.lastSpokenAt = performance.now();
    this.queue = this.queue.filter((item) => item.kind !== "narration");
    this.queue.push({ text: cleaned, kind: "narration" });
    void this.pump();
  }

  /** Flush the utterance being recorded (e.g. the user stops talking early). */
  finish(): void {
    const socket = this.ws;
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: "finish" }));
    }
  }

  reset(): void {
    const socket = this.ws;
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: "reset" }));
    }
    this.update({ partial: "" });
  }

  private stopCapture(): void {
    window.clearTimeout(this.reconnectTimer);
    this.reconnectTimer = undefined;
    this.mic?.stop();
    this.mic = null;
    const socket = this.ws;
    this.ws = null;
    if (socket) {
      try {
        socket.onclose = null;
        socket.onerror = null;
        socket.onmessage = null;
        socket.close();
      } catch {
        /* already closed */
      }
    }
  }

  stop(): void {
    this.stoppedByUser = true;
    this.endTurn();
    this.stopCapture();
    this.stopSpeaking();
    this.pendingUtterance = null;
    this.preRoll = [];
    this.update({
      active: false,
      handsFree: false,
      phase: "off",
      partial: "",
      level: 0,
      outLevel: 0,
      downloading: null,
      step: "",
      working: false,
    });
  }

  private fail(message: string): void {
    this.stoppedByUser = true;
    this.endTurn();
    this.stopCapture();
    this.stopSpeaking();
    this.preRoll = [];
    this.update({ active: false, handsFree: false, phase: "off", partial: "", level: 0, outLevel: 0, error: message, step: "", working: false });
  }

  // -- speech output -------------------------------------------------------

  resetStream(): void {
    this.segmentText = "";
    this.spokenIndex = 0;
    this.finishedText = "";
  }

  /** Streamed answer text: speak each sentence as soon as it is complete. */
  feed(text: string): void {
    if (!text) return;
    if (this.turnActive) this.answerArrived();
    if (this.finishedText && !text.startsWith(this.finishedText)) this.finishedText = "";
    if (!text.startsWith(this.segmentText)) {
      this.segmentText = "";
      this.spokenIndex = 0;
    }
    this.segmentText = text;
    const pending = text.slice(this.spokenIndex);
    const { chunks, rest } = splitSpeech(pending);
    if (chunks.length > 0) {
      this.spokenIndex = text.length - rest.length;
      this.enqueue(chunks.map(cleanForSpeech).filter(Boolean));
      return;
    }
    // Nothing complete yet: if the opening sentence is getting long, speak its
    // first clause right away so the answer starts sooner.
    if (this.spokenIndex === 0 && pending.length >= 48) {
      const clause = firstClause(pending);
      if (clause) {
        const piece = cleanForSpeech(clause.piece);
        this.spokenIndex = clause.end;
        if (piece) this.enqueue([piece]);
      }
    }
  }

  /** The current step ended (a tool call follows): speak what is left of it. */
  endSegment(): void {
    const tail = cleanForSpeech(this.segmentText.slice(this.spokenIndex));
    if (tail) this.enqueue([tail]);
    this.segmentText = "";
    this.spokenIndex = 0;
  }

  /** The final answer arrived: speak anything not spoken yet, exactly once. */
  finishSegment(finalText?: string): void {
    if (finalText && finalText === this.finishedText) return;
    if (finalText) {
      this.finishedText = finalText;
      this.feed(finalText);
    }
    this.endSegment();
  }

  /** Speak a complete text (non-streamed, e.g. the speak-replies toggle). */
  speak(text: string): void {
    const cleaned = cleanForSpeech(text);
    if (!cleaned) return;
    const { chunks } = splitSpeech(cleaned + "\n");
    this.enqueue(chunks.length > 0 ? chunks : [cleaned]);
  }

  private enqueue(chunks: string[]): void {
    if (chunks.length === 0) return;
    this.queue.push(...chunks.map((text) => ({ text, kind: "answer" as const })));
    if (this.state.active && this.state.phase !== "speaking" && this.state.phase !== "hearing") {
      this.update({ phase: "speaking" });
    }
    void this.pump();
  }

  private async pump(): Promise<void> {
    if (this.speaking) return;
    this.speaking = true;
    const token = ++this.ttsToken;
    this.playback.resume();
    this.update({ speaking: true });
    while (token === this.ttsToken) {
      while (this.queue.length > 0 && token === this.ttsToken) {
        const chunk = (this.queue.shift() as QueueItem).text;
        let scheduled = false;
        try {
          const response = await fetch(`${API}/voice/speak`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              text: chunk,
              voice: this.state.voice,
              language: this.state.lang,
              format: "pcm",
              rate: this.state.rate,
            }),
          });
          if (!response.ok) throw new Error(`tts HTTP ${response.status}`);
          const sampleRate = Number(response.headers.get("x-sample-rate") || 22_050) || 22_050;
          const buffer = await response.arrayBuffer();
          if (token !== this.ttsToken) break;
          const pcm = new Int16Array(buffer);
          if (pcm.length > 0) {
            this.playback.enqueue(pcm, sampleRate);
            scheduled = true;
          }
        } catch {
          if (token !== this.ttsToken) break;
          if (!this.state.ttsFailed) this.update({ ttsFailed: true });
        }
        if (!scheduled && token === this.ttsToken) {
          await this.browserSpeak(chunk, token);
        }
      }
      if (token !== this.ttsToken) break;
      if (this.queue.length > 0) continue;
      if (this.playback.pendingSeconds <= 0.04) break;
      await new Promise<void>((resolve) => window.setTimeout(resolve, 40));
    }
    if (token === this.ttsToken) {
      this.speaking = false;
      const backToListening =
        this.state.active && (this.state.phase === "speaking" || (this.state.phase === "thinking" && !this.turnActive));
      this.update({
        speaking: false,
        outLevel: 0,
        phase: backToListening ? "listening" : this.state.phase,
      });
    }
  }

  private browserSpeak(text: string, token: number): Promise<void> {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return Promise.resolve();
    if (token !== this.ttsToken) return Promise.resolve();
    return new Promise((resolve) => {
      try {
        const utterance = new SpeechSynthesisUtterance(text);
        utterance.lang = this.state.lang === "en" ? "en-US" : "fa-IR";
        utterance.rate = Math.max(0.5, Math.min(2, this.state.rate / 100));
        utterance.onend = () => resolve();
        utterance.onerror = () => resolve();
        window.speechSynthesis.speak(utterance);
      } catch {
        resolve();
      }
    });
  }

  stopSpeaking(options: { mute?: boolean } = {}): void {
    this.ttsToken += 1;
    this.queue = [];
    this.speaking = false;
    this.playback.stop();
    if (options.mute) {
      this.narrationMuted = true;
      this.pendingDone = null;
      this.lastSpokenAt = performance.now();
    }
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        /* ignore */
      }
    }
    const keepThinking = this.state.active && this.state.phase === "thinking" && this.turnActive;
    if (this.state.speaking || (this.state.active && this.state.phase === "speaking")) {
      this.update({
        speaking: false,
        outLevel: 0,
        phase: keepThinking ? "thinking" : this.state.active ? "listening" : this.state.phase,
      });
    }
    if (options.mute && this.state.step) this.update({ step: "" });
  }
}

export const voiceChat = new VoiceChat();

export function useVoiceChat(): VoiceChatState {
  const [snapshot, setSnapshot] = useState<VoiceChatState>(() => voiceChat.getState());
  useEffect(() => voiceChat.subscribe(setSnapshot), []);
  return snapshot;
}
