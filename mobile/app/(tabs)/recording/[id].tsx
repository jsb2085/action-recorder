import { useCallback, useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  PanResponder,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { useLocalSearchParams, useRouter } from "expo-router";
import { MessageCircle, Pause, Play, Trash2 } from "lucide-react-native";
import { Icon } from "@/components/ui/icon";
import {
  setAudioModeAsync,
  useAudioPlayer,
  useAudioPlayerStatus,
} from "expo-audio";
import * as FileSystem from "expo-file-system/legacy";
import {
  deleteRecording,
  getRecording,
  recordingAudioUrl,
  type Recording,
} from "@/lib/api";

const THUMB_SIZE = 16;

function formatDuration(seconds: number | null) {
  if (seconds == null || !Number.isFinite(seconds)) return "—";
  const s = Math.max(0, Math.round(seconds));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${String(rem).padStart(2, "0")}`;
}

function PlaybackProgress({
  position,
  duration,
  totalSeconds,
  interactive,
  onSeek,
  onScrubbingChange,
}: {
  position: number;
  duration: number;
  totalSeconds: number | null;
  interactive: boolean;
  onSeek: (seconds: number) => void | Promise<void>;
  onScrubbingChange?: (scrubbing: boolean) => void;
}) {
  const trackWidthRef = useRef(0);
  const gestureId = useRef(0);
  const [trackWidth, setTrackWidth] = useState(0);
  const [preview, setPreview] = useState<number | null>(null);
  const [dragging, setDragging] = useState(false);
  const propsRef = useRef({ duration, interactive, onSeek, onScrubbingChange });
  propsRef.current = { duration, interactive, onSeek, onScrubbingChange };

  const timeAt = (locationX: number) => {
    const { duration: dur, interactive: canSeek } = propsRef.current;
    const width = trackWidthRef.current;
    if (!canSeek || width <= 0 || !(dur > 0) || !Number.isFinite(dur)) return null;
    const usable = Math.max(1, width - THUMB_SIZE);
    const ratio = Math.min(1, Math.max(0, (locationX - THUMB_SIZE / 2) / usable));
    return ratio * dur;
  };

  const pan = useRef(
    PanResponder.create({
      onStartShouldSetPanResponder: () => propsRef.current.interactive,
      onMoveShouldSetPanResponder: () => propsRef.current.interactive,
      onStartShouldSetPanResponderCapture: () => propsRef.current.interactive,
      onPanResponderTerminationRequest: () => false,
      onPanResponderGrant: (event) => {
        const time = timeAt(event.nativeEvent.locationX);
        if (time == null) return;
        gestureId.current += 1;
        setDragging(true);
        propsRef.current.onScrubbingChange?.(true);
        setPreview(time);
      },
      onPanResponderMove: (event) => {
        const time = timeAt(event.nativeEvent.locationX);
        if (time == null) return;
        setPreview(time);
      },
      onPanResponderRelease: (event) => {
        const time = timeAt(event.nativeEvent.locationX);
        const id = gestureId.current;
        setDragging(false);
        propsRef.current.onScrubbingChange?.(false);
        if (time == null) {
          setPreview(null);
          return;
        }
        setPreview(time);
        void Promise.resolve(propsRef.current.onSeek(time)).catch(() => {
          if (gestureId.current === id) setPreview(null);
        });
      },
      onPanResponderTerminate: () => {
        gestureId.current += 1;
        setDragging(false);
        propsRef.current.onScrubbingChange?.(false);
        setPreview(null);
      },
    }),
  ).current;

  const positionRef = useRef(position);
  positionRef.current = position;

  useEffect(() => {
    if (preview == null || dragging) return;
    if (
      Number.isFinite(positionRef.current) &&
      Math.abs(positionRef.current - preview) <= 0.4
    ) {
      setPreview(null);
    }
  }, [dragging, position, preview]);

  useEffect(() => {
    if (preview == null || dragging) return;
    const timer = setTimeout(() => setPreview(null), 600);
    return () => clearTimeout(timer);
  }, [dragging, preview]);

  const safeDuration = Number.isFinite(duration) && duration > 0 ? duration : 0;
  const safePosition = Number.isFinite(position) ? Math.max(0, position) : 0;
  const shown =
    preview ?? (safeDuration > 0 ? Math.min(safePosition, safeDuration) : safePosition);
  const ratio = safeDuration > 0 ? Math.min(1, Math.max(0, shown / safeDuration)) : 0;
  const thumbLeft =
    trackWidth > 0 ? ratio * Math.max(0, trackWidth - THUMB_SIZE) : 0;
  const totalLabel = safeDuration > 0 ? safeDuration : totalSeconds;

  return (
    <View style={styles.progressRow}>
      <Text style={styles.time}>{formatDuration(shown)}</Text>
      <View
        style={styles.trackHit}
        accessibilityRole="adjustable"
        accessibilityLabel="Playback progress"
        accessibilityState={{ disabled: !interactive }}
        accessibilityValue={{
          min: 0,
          max: Math.max(0, Math.round(totalLabel ?? 0)),
          now: Math.max(0, Math.round(shown)),
          text: `${formatDuration(shown)} of ${formatDuration(totalLabel)}`,
        }}
        onLayout={(event) => {
          const width = event.nativeEvent.layout.width;
          trackWidthRef.current = width;
          setTrackWidth((current) => (current === width ? current : width));
        }}
        {...(interactive ? pan.panHandlers : {})}
      >
        <View pointerEvents="none" style={styles.track}>
          <View
            pointerEvents="none"
            style={[styles.fill, { width: `${ratio * 100}%` }]}
          />
        </View>
        {interactive ? (
          <View pointerEvents="none" style={[styles.thumb, { left: thumbLeft }]} />
        ) : null}
      </View>
      <Text style={[styles.time, styles.timeEnd]}>
        {formatDuration(totalLabel)}
      </Text>
    </View>
  );
}

export default function RecordingDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const [recording, setRecording] = useState<Recording | null>(null);
  const [audioUri, setAudioUri] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [scrubbing, setScrubbing] = useState(false);

  const player = useAudioPlayer(audioUri, { updateInterval: 100 });
  const status = useAudioPlayerStatus(player);

  const load = useCallback(async () => {
    if (!id) return;
    setLoading(true);
    setError(null);
    try {
      const data = await getRecording(id);
      setRecording(data);
      const audio = await recordingAudioUrl(id);
      const target =
        (FileSystem.cacheDirectory || FileSystem.documentDirectory || "") +
        `recording-${id}.m4a`;
      const result = await FileSystem.downloadAsync(audio.url, target, {
        headers: audio.headers,
      });
      setAudioUri(result.uri);
      await setAudioModeAsync({ playsInSilentMode: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load");
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  if (loading) {
    return (
      <View style={styles.centered}>
        <ActivityIndicator color="#ffffff" />
      </View>
    );
  }

  if (!recording) {
    return (
      <View style={styles.centered}>
        <Text style={styles.error}>{error || "Recording not found"}</Text>
      </View>
    );
  }

  const durationReady =
    status.isLoaded && Number.isFinite(status.duration) && status.duration > 0;

  return (
    <ScrollView
      style={styles.scroll}
      contentContainerStyle={styles.container}
      scrollEnabled={!scrubbing}
    >
      <Text style={styles.title}>{recording.title || "Untitled recording"}</Text>
      <Text style={styles.meta}>
        {new Date(recording.created_at).toLocaleString()} · {recording.status}
      </Text>

      <PlaybackProgress
        position={status.isLoaded ? status.currentTime : 0}
        duration={durationReady ? status.duration : 0}
        totalSeconds={durationReady ? status.duration : recording.duration_seconds}
        interactive={Boolean(audioUri) && durationReady}
        onSeek={(seconds) => player.seekTo(seconds)}
        onScrubbingChange={setScrubbing}
      />

      <View style={styles.actions}>
        <Pressable
          style={styles.iconButton}
          onPress={() => {
            if (status.playing) player.pause();
            else player.play();
          }}
          disabled={!audioUri}
          accessibilityRole="button"
          accessibilityLabel={status.playing ? "Pause" : "Play"}
        >
          <Icon
            as={status.playing ? Pause : Play}
            color="#ffffff"
            size={22}
          />
        </Pressable>
        <Pressable
          style={styles.iconButton}
          onPress={() =>
            router.push({
              pathname: "/(tabs)/chat",
              params: { recordingId: recording.id },
            })
          }
          accessibilityRole="button"
          accessibilityLabel="Chat about this"
        >
          <Icon as={MessageCircle} color="#ffffff" size={22} />
        </Pressable>
        <Pressable
          style={styles.iconButton}
          onPress={() => {
            Alert.alert(
              "Delete recording?",
              recording.title || "Untitled recording",
              [
                { text: "Cancel", style: "cancel" },
                {
                  text: "Delete",
                  style: "destructive",
                  onPress: () => {
                    void (async () => {
                      try {
                        await deleteRecording(recording.id);
                        router.back();
                      } catch (err) {
                        Alert.alert(
                          "Could not delete",
                          err instanceof Error ? err.message : "Failed to delete",
                        );
                      }
                    })();
                  },
                },
              ],
            );
          }}
          accessibilityRole="button"
          accessibilityLabel="Delete"
        >
          <Icon as={Trash2} color="#fca5a5" size={22} />
        </Pressable>
      </View>

      {error ? <Text style={styles.error}>{error}</Text> : null}

      <Text style={styles.section}>Summary</Text>
      <Text style={styles.body}>
        {recording.summary ||
          (recording.status === "processing"
            ? "Still processing…"
            : "No summary yet.")}
      </Text>

      {(recording.takeaways?.length ?? 0) > 0 ? (
        <>
          <Text style={styles.section}>Key takeaways</Text>
          {recording.takeaways?.map((item) => (
            <Text key={item.id} style={styles.body}>
              • {item.text}
            </Text>
          ))}
        </>
      ) : null}

      {(recording.tasks?.length ?? 0) > 0 ? (
        <>
          <Text style={styles.section}>Next</Text>
          {recording.tasks?.map((item) => (
            <Text key={item.id} style={styles.body}>
              • {item.text}
            </Text>
          ))}
        </>
      ) : null}

      <Text style={styles.section}>Transcript</Text>
      <Text style={styles.body}>
        {recording.transcript ||
          (recording.status === "processing"
            ? "Transcript will appear when ready."
            : recording.error || "No transcript.")}
      </Text>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  centered: { flex: 1, alignItems: "center", justifyContent: "center" },
  scroll: { flex: 1, backgroundColor: "transparent" },
  container: { padding: 20, gap: 10, backgroundColor: "transparent", flexGrow: 1 },
  title: { fontSize: 24, fontWeight: "700", color: "#f8fafc" },
  meta: { color: "#cbd5e1", marginBottom: 8 },
  progressRow: { flexDirection: "row", alignItems: "center", gap: 12 },
  time: {
    color: "#f8fafc",
    fontSize: 13,
    fontWeight: "600",
    fontVariant: ["tabular-nums"],
    minWidth: 44,
  },
  timeEnd: { textAlign: "right" },
  trackHit: { flex: 1, height: 44, justifyContent: "center" },
  track: {
    height: 6,
    borderRadius: 999,
    backgroundColor: "rgba(255,255,255,0.32)",
    overflow: "hidden",
  },
  fill: { height: "100%", borderRadius: 999, backgroundColor: "#ffffff" },
  thumb: {
    position: "absolute",
    top: (44 - THUMB_SIZE) / 2,
    width: THUMB_SIZE,
    height: THUMB_SIZE,
    borderRadius: THUMB_SIZE / 2,
    backgroundColor: "#ffffff",
    shadowColor: "#0b1b2b",
    shadowOpacity: 0.3,
    shadowRadius: 2,
    shadowOffset: { width: 0, height: 1 },
  },
  actions: { flexDirection: "row", alignItems: "center", gap: 8 },
  iconButton: {
    width: 40,
    height: 40,
    alignItems: "center",
    justifyContent: "center",
  },
  section: {
    marginTop: 16,
    fontSize: 13,
    fontWeight: "700",
    color: "#ffffff",
    textTransform: "uppercase",
    letterSpacing: 0.4,
  },
  body: { fontSize: 16, lineHeight: 24, color: "#e2e8f0" },
  error: { color: "#fca5a5" },
});
