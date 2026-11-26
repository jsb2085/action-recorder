import AsyncStorage from "@react-native-async-storage/async-storage";
import { syncNativeSettings } from "./recorder";

const KEYS = {
  baseUrl: "action_recorder.base_url",
  token: "action_recorder.bearer_token",
  threadId: "action_recorder.thread_id",
} as const;

export type AppSettings = {
  baseUrl: string;
  bearerToken: string;
};

const DEFAULTS: AppSettings = {
  baseUrl: "http://127.0.0.1:8000",
  bearerToken: "",
};

export async function loadSettings(): Promise<AppSettings> {
  const [baseUrl, bearerToken] = await Promise.all([
    AsyncStorage.getItem(KEYS.baseUrl),
    AsyncStorage.getItem(KEYS.token),
  ]);
  return {
    baseUrl: (baseUrl || DEFAULTS.baseUrl).replace(/\/$/, ""),
    bearerToken: bearerToken || DEFAULTS.bearerToken,
  };
}

export async function saveSettings(settings: AppSettings): Promise<void> {
  const next = {
    baseUrl: settings.baseUrl.trim().replace(/\/$/, ""),
    bearerToken: settings.bearerToken.trim(),
  };
  await Promise.all([
    AsyncStorage.setItem(KEYS.baseUrl, next.baseUrl),
    AsyncStorage.setItem(KEYS.token, next.bearerToken),
  ]);
  try {
    await syncNativeSettings(next.baseUrl, next.bearerToken);
  } catch {
    // Native module may be unavailable outside a development build.
  }
}

export async function loadThreadId(): Promise<string | null> {
  return AsyncStorage.getItem(KEYS.threadId);
}

export async function saveThreadId(threadId: string | null): Promise<void> {
  if (!threadId) {
    await AsyncStorage.removeItem(KEYS.threadId);
    return;
  }
  await AsyncStorage.setItem(KEYS.threadId, threadId);
}
