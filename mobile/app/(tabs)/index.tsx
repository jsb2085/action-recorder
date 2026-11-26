import { useCallback, useEffect, useRef, useState } from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";
import {
  getRecorderState,
  isNativeRecorderAvailable,
  requestMicPermission,
  startRecording,
  stopRecording,
  subscribeRecorderEvents,
  subscribeRecorderLevels,
} from "@/lib/recorder";

const BAR_COUNT = 42;

function formatElapsed(seconds: number) {
  const total = Math.max(0, Math.floor(seconds * 100));
  const centiseconds = total % 100;
  const whole = Math.floor(total / 100);
  const minutes = Math.floor(whole / 60);
  const rem = whole % 60;
  return `${String(minutes).padStart(2, "0")}:${String(rem).padStart(2, "0")}.${String(centiseconds).padStart(2, "0")}`;
}

function Waveform({ levels, active }: { levels: number[]; active: boolean }) {
  return (
    <View style={styles.wave}>
      {levels.map((level, index) => {
        const amount = active ? Math.max(0.08, Math.min(1, level)) : 0.06;
        return (
          <View
            key={index}
            style={[
              styles.bar,
              {
                height: 4 + amount * 52,
                opacity: active ? 0.45 + amount * 0.55 : 0.35,
              },
            ]}
          />
        );
      })}
    </View>
  );
}

export default function RecordScreen() {
  const [available, setAvailable] = useState(isNativeRecorderAvailable());
  const [isRecording, setIsRecording] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [levels, setLevels] = useState<number[]>(() => Array(BAR_COUNT).fill(0));
  const liveRef = useRef(false);

  const applyState = useCallback(
    (state: {
      isRecording: boolean;
      startedAt: number | null;
      durationSeconds: number;
    }) => {
      const live = Boolean(state.isRecording && state.startedAt);
      liveRef.current = live;
      setIsRecording(state.isRecording);
      if (live && state.startedAt) {
        setStartedAt(state.startedAt);
        setElapsed(state.durationSeconds);
      } else {
        setStartedAt(null);
        setElapsed(0);
        setLevels(Array(BAR_COUNT).fill(0));
      }
    },
    [],
  );

  const refresh = useCallback(async () => {
    if (!isNativeRecorderAvailable()) {
      setAvailable(false);
      return;
    }
    setAvailable(true);
    applyState(await getRecorderState());
  }, [applyState]);

  useEffect(() => {
    void refresh();
    return subscribeRecorderEvents(applyState);
  }, [refresh, applyState]);

  useEffect(() => {
    return subscribeRecorderLevels((level) => {
      if (!liveRef.current) return;
      setLevels((current) => [...current.slice(1), level]);
    });
  }, []);

  useEffect(() => {
    if (!isRecording || !startedAt) return;
    const origin = startedAt;
    const id = setInterval(() => {
      if (!liveRef.current) return;
      setElapsed((Date.now() - origin) / 1000);
    }, 50);
    return () => clearInterval(id);
  }, [isRecording, startedAt]);

  const onToggle = async () => {
    setBusy(true);
    setMessage(null);
    try {
      if (!isNativeRecorderAvailable()) {
        setMessage("Install a development build to record from this phone.");
        return;
      }
      if (!isRecording) {
        const allowed = await requestMicPermission();
        if (!allowed) {
          setMessage("Microphone permission is required.");
          return;
        }
        liveRef.current = true;
        setLevels(Array(BAR_COUNT).fill(0));
        applyState(await startRecording());
      } else {
        const result = await stopRecording();
        applyState({
          isRecording: false,
          startedAt: null,
          durationSeconds: 0,
        });
        setMessage(
          result.path ? "Saved. Uploading to your PC." : "Recording stopped.",
        );
      }
    } catch (err) {
      liveRef.current = false;
      setMessage(err instanceof Error ? err.message : "Recording failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <View style={styles.container}>
      <View style={styles.stage}>
        <Text style={styles.title}>New Recording</Text>
        <Text style={styles.timer}>{formatElapsed(isRecording ? elapsed : 0)}</Text>
        <Waveform levels={levels} active={isRecording} />
      </View>

      <Pressable
        accessibilityRole="button"
        accessibilityLabel={isRecording ? "Stop recording" : "Start recording"}
        disabled={busy}
        onPress={() => void onToggle()}
        style={[styles.ring, busy && styles.ringDisabled]}
      >
        <View style={isRecording ? styles.stopMark : styles.startMark} />
      </Pressable>

      <Text style={styles.help}>
        {message ||
          (available
            ? "Tap the button, or use the Action Button."
            : "A development build is required for the microphone.")}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: "transparent",
    alignItems: "center",
    paddingHorizontal: 28,
    paddingBottom: 36,
  },
  stage: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    gap: 18,
    width: "100%",
  },
  title: {
    color: "#f8fafc",
    fontSize: 22,
    fontWeight: "600",
  },
  timer: {
    color: "#f8fafc",
    fontSize: 20,
    fontVariant: ["tabular-nums"],
    fontWeight: "500",
  },
  wave: {
    height: 72,
    width: "100%",
    marginTop: 12,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 3,
  },
  bar: {
    width: 3,
    borderRadius: 2,
    backgroundColor: "#ffffff",
  },
  ring: {
    width: 84,
    height: 84,
    borderRadius: 42,
    borderWidth: 3,
    borderColor: "#ffffff",
    alignItems: "center",
    justifyContent: "center",
    marginBottom: 18,
  },
  ringDisabled: { opacity: 0.6 },
  startMark: {
    width: 28,
    height: 28,
    borderRadius: 14,
    backgroundColor: "#ffffff",
  },
  stopMark: {
    width: 26,
    height: 26,
    borderRadius: 6,
    backgroundColor: "#ffffff",
  },
  help: {
    minHeight: 20,
    textAlign: "center",
    color: "#cbd5e1",
    fontSize: 13,
  },
});
