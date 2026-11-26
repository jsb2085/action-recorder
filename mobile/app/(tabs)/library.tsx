import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  FlatList,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { useFocusEffect, useRouter } from "expo-router";
import { MessageCircle, Trash2 } from "lucide-react-native";
import { Icon } from "@/components/ui/icon";
import { deleteRecording, listRecordings, type Recording } from "@/lib/api";
import {
  applyLibraryView,
  type SortKey,
  type StatusFilter,
  type WhenFilter,
} from "@/lib/library-view";

function formatDate(iso: string) {
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

function formatDuration(seconds: number | null) {
  if (seconds == null) return "—";
  const s = Math.round(seconds);
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${String(rem).padStart(2, "0")}`;
}

const SORTS: { key: SortKey; label: string }[] = [
  { key: "newest", label: "Newest" },
  { key: "oldest", label: "Oldest" },
  { key: "longest", label: "Longest" },
  { key: "shortest", label: "Shortest" },
];

const STATUSES: { key: StatusFilter; label: string }[] = [
  { key: "all", label: "All" },
  { key: "ready", label: "Ready" },
  { key: "processing", label: "Processing" },
  { key: "failed", label: "Failed" },
];

const WINDOWS: { key: WhenFilter; label: string }[] = [
  { key: "all", label: "Any time" },
  { key: "today", label: "Today" },
  { key: "week", label: "7 days" },
  { key: "month", label: "30 days" },
];

function FilterChip({
  label,
  active,
  onPress,
}: {
  label: string;
  active: boolean;
  onPress: () => void;
}) {
  return (
    <Pressable
      onPress={onPress}
      style={[styles.chip, active && styles.chipActive]}
    >
      <Text style={[styles.chipText, active && styles.chipTextActive]}>
        {label}
      </Text>
    </Pressable>
  );
}

export default function LibraryScreen() {
  const router = useRouter();
  const [items, setItems] = useState<Recording[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [sort, setSort] = useState<SortKey>("newest");
  const [status, setStatus] = useState<StatusFilter>("all");
  const [when, setWhen] = useState<WhenFilter>("all");

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedQuery(query), 250);
    return () => clearTimeout(timer);
  }, [query]);

  const load = useCallback(async () => {
    setError(null);
    try {
      const data = await listRecordings(debouncedQuery);
      setItems(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load");
    } finally {
      setLoading(false);
    }
  }, [debouncedQuery]);

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  const confirmDelete = useCallback((item: Recording) => {
    Alert.alert("Delete recording?", item.title || "Untitled recording", [
      { text: "Cancel", style: "cancel" },
      {
        text: "Delete",
        style: "destructive",
        onPress: () => {
          void (async () => {
            try {
              await deleteRecording(item.id);
              setItems((current) => current.filter((row) => row.id !== item.id));
            } catch (err) {
              Alert.alert(
                "Could not delete",
                err instanceof Error ? err.message : "Failed to delete",
              );
            }
          })();
        },
      },
    ]);
  }, []);

  const searching = debouncedQuery.trim().length > 0;
  const filtering = status !== "all" || when !== "all";
  const visible = useMemo(
    () => applyLibraryView(items, { sort, status, when }),
    [items, sort, status, when],
  );

  return (
    <View style={styles.screen}>
      <TextInput
        value={query}
        onChangeText={setQuery}
        placeholder="Search titles, summaries, transcripts"
        placeholderTextColor="#94a3b8"
        autoCapitalize="none"
        autoCorrect={false}
        clearButtonMode="while-editing"
        style={styles.search}
      />
      <ScrollView
        horizontal
        style={styles.filterScroll}
        showsHorizontalScrollIndicator={false}
        contentContainerStyle={styles.filters}
        keyboardShouldPersistTaps="handled"
      >
        {SORTS.map((option) => (
          <FilterChip
            key={option.key}
            label={option.label}
            active={sort === option.key}
            onPress={() => setSort(option.key)}
          />
        ))}
        <View style={styles.filterDivider} />
        {STATUSES.map((option) => (
          <FilterChip
            key={option.key}
            label={option.label}
            active={status === option.key}
            onPress={() => setStatus(option.key)}
          />
        ))}
        <View style={styles.filterDivider} />
        {WINDOWS.map((option) => (
          <FilterChip
            key={option.key}
            label={option.label}
            active={when === option.key}
            onPress={() => setWhen(option.key)}
          />
        ))}
      </ScrollView>
      {loading && items.length === 0 ? (
        <View style={styles.centered}>
          <ActivityIndicator color="#ffffff" />
        </View>
      ) : (
        <FlatList
          data={visible}
          keyExtractor={(item) => item.id}
          style={styles.listView}
          contentContainerStyle={styles.list}
          keyboardShouldPersistTaps="handled"
          refreshControl={
            <RefreshControl
              refreshing={loading}
              onRefresh={() => void load()}
              tintColor="#e2e8f0"
            />
          }
          ListEmptyComponent={
            <Text style={styles.empty}>
              {error ||
                (searching || filtering
                  ? "No recordings match those filters."
                  : "No recordings yet. Capture one from the Record tab.")}
            </Text>
          }
          ListHeaderComponent={
            error && items.length > 0 ? (
              <Text style={styles.error}>{error}</Text>
            ) : null
          }
          renderItem={({ item }) => (
            <Pressable
              style={styles.row}
              onPress={() => router.push(`/(tabs)/recording/${item.id}`)}
            >
              <View style={{ flex: 1, gap: 4 }}>
                <Text style={styles.title}>
                  {item.title || "Untitled recording"}
                </Text>
                <Text style={styles.meta}>
                  {formatDate(item.created_at)} ·{" "}
                  {formatDuration(item.duration_seconds)} · {item.status}
                </Text>
                {item.summary ? (
                  <Text numberOfLines={2} style={styles.summary}>
                    {item.summary}
                  </Text>
                ) : null}
              </View>
              <View style={styles.actions}>
                <Pressable
                  onPress={() =>
                    router.push({
                      pathname: "/(tabs)/chat",
                      params: { recordingId: item.id },
                    })
                  }
                  accessibilityRole="button"
                  accessibilityLabel="Chat"
                  hitSlop={4}
                  style={styles.iconButton}
                >
                  <Icon as={MessageCircle} color="#ffffff" size={20} />
                </Pressable>
                <Pressable
                  onPress={() => confirmDelete(item)}
                  accessibilityRole="button"
                  accessibilityLabel="Delete"
                  hitSlop={4}
                  style={styles.iconButton}
                >
                  <Icon as={Trash2} color="#fca5a5" size={20} />
                </Pressable>
              </View>
            </Pressable>
          )}
        />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: "transparent" },
  search: {
    marginHorizontal: 16,
    marginTop: 12,
    marginBottom: 4,
    backgroundColor: "rgba(15, 23, 42, 0.55)",
    borderRadius: 12,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: "rgba(255, 255, 255, 0.16)",
    paddingHorizontal: 14,
    paddingVertical: 12,
    fontSize: 16,
    color: "#f8fafc",
  },
  filterScroll: { flexGrow: 0, flexShrink: 0 },
  filters: {
    paddingHorizontal: 16,
    paddingTop: 8,
    paddingBottom: 4,
    gap: 8,
    alignItems: "center",
  },
  filterDivider: {
    width: StyleSheet.hairlineWidth,
    alignSelf: "stretch",
    backgroundColor: "rgba(255, 255, 255, 0.28)",
    marginHorizontal: 4,
  },
  chip: {
    backgroundColor: "#ffffff",
    borderRadius: 999,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: "#ffffff",
    paddingHorizontal: 12,
    paddingVertical: 7,
  },
  chipActive: {
    backgroundColor: "#243748",
    borderColor: "#243748",
  },
  chipText: { color: "#243748", fontSize: 13, fontWeight: "600" },
  chipTextActive: { color: "#ffffff" },
  centered: { flex: 1, alignItems: "center", justifyContent: "center" },
  listView: { flex: 1 },
  list: { padding: 16, gap: 10, backgroundColor: "transparent" },
  empty: { color: "#cbd5e1", textAlign: "center", marginTop: 40 },
  error: { color: "#fca5a5", marginBottom: 8 },
  row: {
    backgroundColor: "rgba(15, 23, 42, 0.55)",
    borderRadius: 14,
    padding: 16,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: "rgba(255, 255, 255, 0.14)",
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
  },
  actions: { gap: 4 },
  iconButton: {
    width: 36,
    height: 36,
    alignItems: "center",
    justifyContent: "center",
  },
  title: { fontSize: 17, fontWeight: "600", color: "#f8fafc" },
  meta: { fontSize: 13, color: "#cbd5e1" },
  summary: { fontSize: 14, color: "#e2e8f0", marginTop: 2 },
});
