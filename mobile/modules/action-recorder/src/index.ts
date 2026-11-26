import { NativeModule, requireNativeModule } from "expo-modules-core";
import { Platform } from "react-native";

export type RecorderState = {
  isRecording: boolean;
  startedAt: number | null;
  durationSeconds: number;
};

type ActionRecorderModuleType = NativeModule & {
  getState(): Promise<RecorderState>;
  start(): Promise<RecorderState>;
  stop(): Promise<{
    isRecording: boolean;
    path: string | null;
    durationSeconds: number;
  }>;
  syncSettings(baseUrl: string, bearerToken: string): Promise<void>;
  requestPermission(): Promise<boolean>;
};

let mod: ActionRecorderModuleType | null = null;

export function getActionRecorderModule(): ActionRecorderModuleType | null {
  if (Platform.OS !== "ios") return null;
  if (!mod) {
    try {
      mod = requireNativeModule<ActionRecorderModuleType>("ActionRecorder");
    } catch {
      mod = null;
    }
  }
  return mod;
}

export default getActionRecorderModule;
