import { Platform } from "react-native";
import { requireOptionalNativeModule } from "expo-modules-core";

export type RecorderState = {
  isRecording: boolean;
  startedAt: number | null;
  durationSeconds: number;
};

type LevelEvent = { level?: number | string };

type ActionRecorderNative = {
  getState: () => Promise<RecorderState>;
  start: () => Promise<RecorderState>;
  stop: () => Promise<{
    isRecording: boolean;
    path: string | null;
    durationSeconds: number;
  }>;
  syncSettings: (baseUrl: string, bearerToken: string) => Promise<void>;
  requestPermission: () => Promise<boolean>;
  addListener(
    event: "ActionRecorderState",
    listener: (state: RecorderState) => void,
  ): { remove: () => void };
  addListener(
    event: "ActionRecorderLevel",
    listener: (event: LevelEvent) => void,
  ): { remove: () => void };
};

function normalizeLevel(event: LevelEvent | number): number {
  const raw = typeof event === "number" ? event : event?.level;
  const level = typeof raw === "number" ? raw : typeof raw === "string" ? Number(raw) : 0;
  if (!Number.isFinite(level)) return 0;
  return Math.max(0, Math.min(1, level));
}

function getModule(): ActionRecorderNative | null {
  if (Platform.OS !== "ios") return null;
  return requireOptionalNativeModule<ActionRecorderNative>("ActionRecorder");
}

export function isNativeRecorderAvailable(): boolean {
  return !!getModule();
}

export async function getRecorderState(): Promise<RecorderState> {
  const mod = getModule();
  if (!mod) throw new Error("Native recorder unavailable");
  return mod.getState();
}

export async function startRecording(): Promise<RecorderState> {
  const mod = getModule();
  if (!mod) throw new Error("Native recorder unavailable");
  return mod.start();
}

export async function stopRecording(): Promise<{
  isRecording: boolean;
  path: string | null;
  durationSeconds: number;
}> {
  const mod = getModule();
  if (!mod) throw new Error("Native recorder unavailable");
  return mod.stop();
}

export async function requestMicPermission(): Promise<boolean> {
  const mod = getModule();
  if (!mod) return false;
  return mod.requestPermission();
}

export async function syncNativeSettings(
  baseUrl: string,
  bearerToken: string,
): Promise<void> {
  const mod = getModule();
  if (!mod) return;
  await mod.syncSettings(baseUrl, bearerToken);
}

export function subscribeRecorderEvents(
  listener: (state: RecorderState) => void,
): () => void {
  const mod = getModule();
  if (!mod) return () => undefined;
  const sub = mod.addListener("ActionRecorderState", listener);
  return () => sub.remove();
}

export function subscribeRecorderLevels(
  listener: (level: number) => void,
): () => void {
  const mod = getModule();
  if (!mod) return () => undefined;
  const sub = mod.addListener("ActionRecorderLevel", (event) => {
    listener(normalizeLevel(event));
  });
  return () => sub.remove();
}
