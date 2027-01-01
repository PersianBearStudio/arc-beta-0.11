/**
 * Voice chat controller.
 *
 * The microphone is streamed as 16 kHz mono PCM over `/ws/voice` to the native
 * core, where TinyASR transcribes it live and its end-of-turn head decides when
 * an utterance is complete. Replies are spoken sentence by sentence through the
 * neural TTS endpoint (`/api/voice/speak`); barge-in stops playback the moment
 * the microphone hears the user again.
 */
import { useEffect, useState } from "react";
import { API, WS_URL } from "./api";

export type VoicePhase = "off" | "connecting" | "listening" | "hearing" | "thinking" | "speaking";

export interface VoiceChatState {
  active: boolean;
  handsFree: boolean;
  phase: VoicePhase;
  /** Live transcript of the utterance being spoken right now. */
  partial: string;
  /** Microphone level 0..1. */
  level: number;
  error: string | null;
  lang: "fa" | "en";
  voice: string;
  speaking: boolean;
  lastHeard: string;
  downloading: { file: string; percent: number } | null;
  ready: boolean;
  ttsFailed: boolean;
}

type Listener = (state: VoiceChatState) => void;

const BARGE_IN_LEVEL = 0.16;
const BARGE_IN_MS = 280;
const MAX_CHUNK_CHARS = 240;
const LEVEL_INTERVAL_MS = 70;

export function defaultVoiceFor(lang: string): string {
  return lang === "en" ? "en-US-AvaNeural" : "fa-IR-DilaraNeural";
}

/** Strip markdown and code so the voice reads prose, not syntax. */
export function cleanForSpeech(text: string): string {
  let value = text;
  value = value.replace(/```[\s\S]*?```/g, " ");
  value = value.replace(/`([^`]*)`/g, "$1");
  value = value.replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1");
  value = value.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1");
  value = value.replace(/https?:\/\/\S+/g, " ");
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

export interface VoiceHandlers {
  /** True while an agent turn is already running. */
  isBusy: () => boolean;
  /** A finished utterance, ready to be sent as a chat turn. */
  onUtterance: (text: string) => void;
}

class VoiceChat {
  private state: VoiceChatState = {
    active: false,
    handsFree: false,
    phase: "off",
    partial: "",
    level: 0,
    error: null,
    lang: "fa",
    voice: "fa-IR-DilaraNeural",
    speaking: false,
    lastHeard: "",
    downloading: null,
    ready: false,
    ttsFailed: false,
  };
  private listeners = new Set<Listener>();
  private ws: WebSocket | null = null;
  private mic: MicCapture | null = null;
  private handlers: VoiceHandlers | null = null;
  private audio: HTMLAudioElement | null = null;
  private queue: string[] = [];
  private speaking = false;
  private ttsToken = 0;
  private segmentText = "";
  private spokenIndex = 0;
  private finishedText = "";
  private pendingUtterance: string | null = null;
  private bargeSince = 0;
  private levelStamp = 0;
  private stoppedByUser = false;
  private reconnectAttempts = 0;
  private reconnectTimer: number | undefined;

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

  setConfig(config: { lang?: "fa" | "en"; voice?: string }): void {
    const lang = config.lang ?? this.state.lang;
    const voice = config.voice ?? this.state.voice;
    const langChanged = lang !== this.state.lang;
    this.update({ lang, voice });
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
    this.stoppedByUser = false;
    this.reconnectAttempts = 0;
    this.pendingUtterance = null;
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
        const phase = this.state.phase === "speaking" || this.state.phase === "thinking" ? this.state.phase : text ? "hearing" : "listening";
        this.update({ partial: text, phase });
        break;
      }
      case "commit": {
        if (!this.state.active) break;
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
    const socket = this.ws;
    if (!socket || socket.readyState !== WebSocket.OPEN) return;
    if (pcm.length === 0) return;
    socket.send(pcm.buffer.slice(pcm.byteOffset, pcm.byteOffset + pcm.byteLength));
  }

  private handleLevel(level: number): void {
    const now = performance.now();
    if (now - this.levelStamp >= LEVEL_INTERVAL_MS) {
      this.levelStamp = now;
      this.update({ level });
    }
    if (this.speaking) {
      if (level > BARGE_IN_LEVEL) {
        if (this.bargeSince === 0) this.bargeSince = now;
        if (now - this.bargeSince >= BARGE_IN_MS) {
          this.bargeSince = 0;
          this.stopSpeaking();
        }
      } else {
        this.bargeSince = 0;
      }
    } else {
      this.bargeSince = 0;
    }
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
    this.stopCapture();
    this.stopSpeaking();
    this.pendingUtterance = null;
    this.update({
      active: false,
      handsFree: false,
      phase: "off",
      partial: "",
      level: 0,
      downloading: null,
    });
  }

  private fail(message: string): void {
    this.stoppedByUser = true;
    this.stopCapture();
    this.stopSpeaking();
    this.update({ active: false, handsFree: false, phase: "off", partial: "", level: 0, error: message });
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
    this.queue.push(...chunks);
    if (this.state.active && this.state.phase !== "speaking" && this.state.phase !== "hearing") {
      this.update({ phase: "speaking" });
    }
    void this.pump();
  }

  private async pump(): Promise<void> {
    if (this.speaking) return;
    this.speaking = true;
    const token = ++this.ttsToken;
    this.update({ speaking: true });
    while (this.queue.length > 0 && token === this.ttsToken) {
      const chunk = this.queue.shift() as string;
      let played = false;
      try {
        const response = await fetch(`${API}/voice/speak`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: chunk, voice: this.state.voice, language: this.state.lang }),
        });
        if (!response.ok) throw new Error(`tts HTTP ${response.status}`);
        const blob = await response.blob();
        if (token !== this.ttsToken) break;
        await this.playBlob(blob, token);
        played = true;
      } catch {
        if (token !== this.ttsToken) break;
        if (!this.state.ttsFailed) this.update({ ttsFailed: true });
      }
      if (!played && token === this.ttsToken) {
        await this.browserSpeak(chunk, token);
      }
    }
    if (token === this.ttsToken) {
      this.speaking = false;
      const phase = this.state.active ? (this.state.handsFree ? "listening" : this.state.phase) : this.state.phase;
      this.update({ speaking: false, phase: this.state.active && this.state.phase === "speaking" ? phase : this.state.phase });
    }
  }

  private playBlob(blob: Blob, token: number): Promise<void> {
    return new Promise((resolve) => {
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      this.audio = audio;
      let settled = false;
      const done = () => {
        if (settled) return;
        settled = true;
        URL.revokeObjectURL(url);
        if (this.audio === audio) this.audio = null;
        resolve();
      };
      audio.onended = done;
      audio.onerror = done;
      audio.onpause = () => {
        if (token !== this.ttsToken) done();
      };
      audio.play().catch(done);
    });
  }

  private browserSpeak(text: string, token: number): Promise<void> {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return Promise.resolve();
    if (token !== this.ttsToken) return Promise.resolve();
    return new Promise((resolve) => {
      try {
        const utterance = new SpeechSynthesisUtterance(text);
        utterance.lang = this.state.lang === "en" ? "en-US" : "fa-IR";
        utterance.onend = () => resolve();
        utterance.onerror = () => resolve();
        window.speechSynthesis.speak(utterance);
      } catch {
        resolve();
      }
    });
  }

  stopSpeaking(): void {
    this.ttsToken += 1;
    this.queue = [];
    this.speaking = false;
    if (this.audio) {
      try {
        this.audio.pause();
      } catch {
        /* ignore */
      }
      this.audio = null;
    }
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        /* ignore */
      }
    }
    if (this.state.speaking || (this.state.active && this.state.phase === "speaking")) {
      this.update({ speaking: false, phase: this.state.active ? "listening" : this.state.phase });
    }
  }
}

export const voiceChat = new VoiceChat();

export function useVoiceChat(): VoiceChatState {
  const [snapshot, setSnapshot] = useState<VoiceChatState>(() => voiceChat.getState());
  useEffect(() => voiceChat.subscribe(setSnapshot), []);
  return snapshot;
}
