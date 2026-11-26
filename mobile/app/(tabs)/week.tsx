import { useCallback, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { useFocusEffect, useRouter } from "expo-router";
import { getInsights, type DigestInsight, type InsightDay } from "@/lib/api";

type DayGroup = {
  recordingId: string;
  title: string;
  takeaways: DigestInsight[];
  tasks: DigestInsight[];
};

function dayLabel(isoDate: string) {
  const [year, month, day] = isoDate.split("-").map(Number);
  const date = new Date(year || 1970, (month || 1) - 1, day || 1);
  const today = new Date();
  const startToday = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const diff = Math.round((startToday.getTime() - date.getTime()) / 86_400_000);
  const formatted = date.toLocaleDateString(undefined, {
    weekday: "long",
    month: "short",
    day: "numeric",
  });
  if (diff === 0) return `Today · ${formatted}`;
  if (diff === 1) return `Yesterday · ${formatted}`;
  return formatted;
}

function groupsFor(day: InsightDay): DayGroup[] {
  const order: string[] = [];
  const map = new Map<string, DayGroup>();
  const add = (item: DigestInsight, kind: "takeaways" | "tasks") => {
    const recordingId = item.recording_id;
    let group = map.get(recordingId);
    if (!group) {
      group = {
        recordingId,
        title: item.recording_title || "Untitled recording",
        takeaways: [],
        tasks: [],
      };
      map.set(recordingId, group);
      order.push(recordingId);
    }
    group[kind].push(item);
  };
  for (const item of day.takeaways) add(item, "takeaways");
  for (const item of day.tasks) add(item, "tasks");
  return order.map((id) => map.get(id)!);
}

function InsightLine({
  item,
  onPress,
}: {
  item: DigestInsight;
  onPress: () => void;
}) {
  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={item.text}
      style={styles.lineHit}
    >
      <Text style={styles.item}>• {item.text}</Text>
    </Pressable>
  );
}

export default function WeekScreen() {
  const router = useRouter();
  const [entries, setEntries] = useState<InsightDay[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const digest = await getInsights(7);
      setEntries(digest.entries);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load");
    } finally {
      setLoading(false);
    }
  }, []);

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  const openRecording = useCallback(
    (recordingId: string) => {
      router.push(`/(tabs)/recording/${recordingId}`);
    },
    [router],
  );

  if (loading && entries.length === 0) {
    return (
      <View style={styles.centered}>
        <ActivityIndicator color="#ffffff" />
      </View>
    );
  }

  return (
    <ScrollView
      style={styles.screen}
      contentContainerStyle={styles.content}
      refreshControl={
        <RefreshControl
          refreshing={loading}
          onRefresh={() => void load()}
          tintColor="#e2e8f0"
        />
      }
    >
      <Text style={styles.intro}>
        Takeaways and next steps from the last 7 days.
      </Text>
      {error ? <Text style={styles.error}>{error}</Text> : null}
      {entries.map((day) => {
        const groups = groupsFor(day);
        if (groups.length === 0) {
          return (
            <View key={day.date} style={styles.emptyDay}>
              <Text style={styles.date}>{dayLabel(day.date)}</Text>
              <Text style={styles.quiet}>Nothing that day.</Text>
            </View>
          );
        }
        return (
          <View key={day.date} style={styles.day}>
            <Text style={styles.date}>{dayLabel(day.date)}</Text>
            {groups.map((group) => (
              <View key={group.recordingId} style={styles.group}>
                <Pressable
                  onPress={() => openRecording(group.recordingId)}
                  accessibilityRole="button"
                  accessibilityLabel={group.title}
                >
                  <Text style={styles.recordingTitle}>{group.title}</Text>
                </Pressable>
                {group.takeaways.length > 0 ? (
                  <View style={styles.block}>
                    <Text style={styles.section}>Key takeaways</Text>
                    {group.takeaways.map((item) => (
                      <InsightLine
                        key={item.id}
                        item={item}
                        onPress={() => openRecording(group.recordingId)}
                      />
                    ))}
                  </View>
                ) : null}
                {group.tasks.length > 0 ? (
                  <View style={styles.block}>
                    <Text style={styles.section}>Next</Text>
                    {group.tasks.map((item) => (
                      <InsightLine
                        key={item.id}
                        item={item}
                        onPress={() => openRecording(group.recordingId)}
                      />
                    ))}
                  </View>
                ) : null}
              </View>
            ))}
          </View>
        );
      })}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: "transparent" },
  content: {
    paddingHorizontal: 16,
    paddingTop: 12,
    paddingBottom: 28,
    gap: 8,
    backgroundColor: "transparent",
  },
  centered: { flex: 1, alignItems: "center", justifyContent: "center" },
  intro: { color: "#cbd5e1", fontSize: 14, marginBottom: 4 },
  error: { color: "#fca5a5", marginBottom: 4 },
  emptyDay: { paddingVertical: 6, paddingHorizontal: 2, gap: 2 },
  day: {
    backgroundColor: "rgba(15, 23, 42, 0.55)",
    borderRadius: 14,
    padding: 14,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: "rgba(255, 255, 255, 0.14)",
    gap: 10,
  },
  date: {
    color: "#cbd5e1",
    fontSize: 13,
    fontWeight: "700",
    letterSpacing: 0.2,
  },
  quiet: { color: "#cbd5e1", fontSize: 14 },
  group: { gap: 6 },
  recordingTitle: { color: "#f8fafc", fontSize: 16, fontWeight: "600" },
  block: { gap: 2 },
  section: {
    color: "#ffffff",
    fontSize: 12,
    fontWeight: "700",
    textTransform: "uppercase",
    letterSpacing: 0.4,
    marginTop: 2,
  },
  lineHit: { paddingVertical: 2 },
  item: { color: "#e2e8f0", fontSize: 15, lineHeight: 21 },
});
