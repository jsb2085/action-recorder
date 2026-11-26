import { useCallback, useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  Animated,
  Easing,
  FlatList,
  Pressable,
  StyleSheet,
  Text,
  useWindowDimensions,
  View,
} from "react-native";
import { useAui } from "@assistant-ui/react-native";
import { Tabs, useFocusEffect, useLocalSearchParams, useRouter } from "expo-router";
import { Plus, Trash2 } from "lucide-react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { Thread } from "@/components/assistant-ui/elements/thread.aui";
import { AppBackground } from "@/components/app-background";
import { Icon } from "@/components/ui/icon";
import {
  createThread,
  deleteThread,
  getThread,
  listThreads,
  type Message,
  type Thread as ChatThread,
} from "@/lib/api";
import { loadThreadId, saveThreadId } from "@/lib/settings";

function ChatsIcon() {
  return (
    <View style={styles.chatsIcon}>
      <View style={styles.chatsBar} />
      <View style={styles.chatsBar} />
    </View>
  );
}

function formatChatDate(iso: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function toRuntimeMessages(messages: Message[]) {
  return messages
    .filter((message) => message.role === "user" || message.role === "assistant")
    .map((message) => ({
      id: message.id,
      role: message.role as "user" | "assistant",
      content: message.content,
      createdAt: new Date(message.created_at),
    }));
}

function ChatDrawerRow({
  item,
  selected,
  onOpen,
  onDelete,
}: {
  item: ChatThread;
  selected: boolean;
  onOpen: () => void;
  onDelete: () => void;
}) {
  const title = item.title || "New chat";
  const meta = [formatChatDate(item.updated_at), item.recording_id ? "Recording" : ""]
    .filter(Boolean)
    .join(" · ");

  return (
    <View style={[styles.row, selected && styles.rowSelected]}>
      <Pressable
        onPress={onOpen}
        accessibilityRole="button"
        accessibilityState={{ selected }}
        accessibilityLabel={title}
        style={styles.rowMain}
      >
        <Text numberOfLines={1} style={styles.rowTitle}>
          {title}
        </Text>
        {meta ? (
          <Text numberOfLines={1} style={styles.rowMeta}>
            {meta}
          </Text>
        ) : null}
      </Pressable>
      <Pressable
        onPress={onDelete}
        accessibilityRole="button"
        accessibilityLabel={`Delete ${title}`}
        hitSlop={8}
        style={styles.iconButton}
      >
        <Icon as={Trash2} color="#fca5a5" size={20} />
      </Pressable>
    </View>
  );
}

export default function ChatScreen() {
  const aui = useAui();
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const { width: screenWidth } = useWindowDimensions();
  const drawerWidth = Math.min(320, Math.round(screenWidth * 0.8));
  const params = useLocalSearchParams<{ recordingId?: string }>();
  const [threads, setThreads] = useState<ChatThread[]>([]);
  const [active, setActive] = useState<ChatThread | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerVisible, setDrawerVisible] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const shownId = useRef<string | null | undefined>(undefined);
  const translateX = useRef(new Animated.Value(-320)).current;
  const backdropOpacity = useRef(new Animated.Value(0)).current;
  const drawerOpenRef = useRef(false);
  const closeDrawerRef = useRef<() => void>(() => {});

  useEffect(() => {
    if (!drawerOpenRef.current) {
      translateX.setValue(-drawerWidth);
    }
  }, [drawerWidth, translateX]);

  const refreshThreads = useCallback(async () => {
    const rows = await listThreads();
    setThreads(rows);
    return rows;
  }, []);

  const closeDrawer = useCallback(() => {
    const wasOpen = drawerOpenRef.current;
    drawerOpenRef.current = false;
    if (wasOpen) setDrawerOpen(false);
    translateX.stopAnimation();
    backdropOpacity.stopAnimation();
    if (!wasOpen) {
      translateX.setValue(-drawerWidth);
      backdropOpacity.setValue(0);
      setDrawerVisible(false);
      return;
    }
    Animated.parallel([
      Animated.timing(translateX, {
        toValue: -drawerWidth,
        duration: 240,
        easing: Easing.in(Easing.cubic),
        useNativeDriver: true,
      }),
      Animated.timing(backdropOpacity, {
        toValue: 0,
        duration: 240,
        easing: Easing.in(Easing.cubic),
        useNativeDriver: true,
      }),
    ]).start(({ finished }) => {
      if (finished && !drawerOpenRef.current) setDrawerVisible(false);
    });
  }, [backdropOpacity, drawerWidth, translateX]);

  const openDrawer = useCallback(() => {
    drawerOpenRef.current = true;
    setDrawerOpen(true);
    setDrawerVisible(true);
    translateX.stopAnimation();
    backdropOpacity.stopAnimation();
    Animated.parallel([
      Animated.timing(translateX, {
        toValue: 0,
        duration: 280,
        easing: Easing.out(Easing.cubic),
        useNativeDriver: true,
      }),
      Animated.timing(backdropOpacity, {
        toValue: 1,
        duration: 280,
        easing: Easing.out(Easing.cubic),
        useNativeDriver: true,
      }),
    ]).start();
    void refreshThreads().catch((err: unknown) => {
      setError(err instanceof Error ? err.message : "Failed to load chats");
    });
  }, [backdropOpacity, refreshThreads, translateX]);

  const toggleDrawer = useCallback(() => {
    if (drawerOpenRef.current) closeDrawer();
    else openDrawer();
  }, [closeDrawer, openDrawer]);

  closeDrawerRef.current = closeDrawer;

  const openThread = useCallback(
    async (thread: ChatThread) => {
      const detail = await getThread(thread.id);
      await saveThreadId(detail.id);
      aui.thread.reset(toRuntimeMessages(detail.messages));
      shownId.current = detail.id;
      setActive(detail);
      closeDrawerRef.current();
    },
    [aui],
  );

  const openNew = useCallback(async () => {
    await saveThreadId(null);
    aui.thread.reset([]);
    shownId.current = null;
    setActive(null);
    closeDrawerRef.current();
  }, [aui]);

  const confirmDelete = useCallback(
    (thread: ChatThread) => {
      Alert.alert("Delete chat?", thread.title || "New chat", [
        { text: "Cancel", style: "cancel" },
        {
          text: "Delete",
          style: "destructive",
          onPress: () => {
            void (async () => {
              try {
                await deleteThread(thread.id);
                setThreads((current) =>
                  current.filter((row) => row.id !== thread.id),
                );
                const storedId = await loadThreadId();
                const wasCurrent =
                  active?.id === thread.id ||
                  shownId.current === thread.id ||
                  storedId === thread.id;
                if (wasCurrent) {
                  await saveThreadId(null);
                  aui.thread.reset([]);
                  shownId.current = null;
                  setActive(null);
                }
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
    },
    [active?.id, aui],
  );

  useFocusEffect(
    useCallback(() => {
      let cancelled = false;
      const recordingId =
        typeof params.recordingId === "string" && params.recordingId
          ? params.recordingId
          : "";

      void (async () => {
        setError(null);
        try {
          if (recordingId) {
            setLoading(true);
            const thread = await createThread({ recordingId });
            if (cancelled) return;
            await openThread(thread);
            router.setParams({ recordingId: "" });
            const rows = await listThreads();
            if (!cancelled) setThreads(rows);
            return;
          }
          if (shownId.current !== undefined) {
            const rows = await listThreads();
            if (!cancelled) setThreads(rows);
            return;
          }
          setLoading(true);
          const [rows, currentId] = await Promise.all([
            listThreads(),
            loadThreadId(),
          ]);
          if (cancelled) return;
          setThreads(rows);
          const current = rows.find((thread) => thread.id === currentId);
          if (current) {
            await openThread(current);
          } else {
            shownId.current = null;
          }
        } catch (err) {
          if (!cancelled) {
            setError(err instanceof Error ? err.message : "Failed to load chats");
          }
        } finally {
          if (!cancelled) setLoading(false);
        }
      })();

      return () => {
        cancelled = true;
      };
    }, [openThread, params.recordingId, router]),
  );

  return (
    <View style={styles.screen}>
      <Tabs.Screen options={{ headerShown: false }} />
      <View style={[styles.bar, { paddingTop: insets.top + 8 }]}>
        <Pressable
          onPress={toggleDrawer}
          accessibilityRole="button"
          accessibilityLabel={drawerOpen ? "Close chats" : "Chats"}
          accessibilityState={{ expanded: drawerOpen }}
          hitSlop={6}
          style={({ pressed }) => [styles.barIcon, pressed && styles.barIconPressed]}
        >
          <ChatsIcon />
        </Pressable>
        <Text numberOfLines={1} style={styles.barTitle}>
          {active?.title || "New chat"}
        </Text>
        <Pressable
          onPress={() => void openNew()}
          accessibilityRole="button"
          accessibilityLabel="New chat"
          hitSlop={6}
          style={({ pressed }) => [styles.barIcon, pressed && styles.barIconPressed]}
        >
          <Icon as={Plus} color="#243748" size={22} />
        </Pressable>
      </View>
      {active?.recording_id ? (
        <Text style={styles.context}>About this recording</Text>
      ) : null}
      {error ? <Text style={styles.error}>{error}</Text> : null}
      <View style={styles.body}>
        <View style={styles.thread}>
          <Thread />
        </View>
        <View pointerEvents="box-none" style={styles.overlay}>
          <Animated.View
            pointerEvents={drawerVisible ? "auto" : "none"}
            style={[styles.backdrop, { opacity: backdropOpacity }]}
          >
            <Pressable
              style={StyleSheet.absoluteFill}
              onPress={closeDrawer}
              accessibilityRole="button"
              accessibilityLabel="Close chats"
            />
          </Animated.View>
          <Animated.View
            pointerEvents={drawerVisible ? "auto" : "none"}
            accessibilityElementsHidden={!drawerVisible}
            importantForAccessibility={
              drawerVisible ? "yes" : "no-hide-descendants"
            }
            style={[
              styles.drawer,
              { width: drawerWidth, transform: [{ translateX }] },
            ]}
          >
            <AppBackground style={styles.drawerSurface}>
              <View style={styles.drawerContent}>
                <Text style={styles.drawerHeading}>Chats</Text>
                {loading && threads.length === 0 ? (
                  <ActivityIndicator color="#ffffff" style={styles.drawerSpinner} />
                ) : (
                  <FlatList
                    data={threads}
                    keyExtractor={(item) => item.id}
                    extraData={active?.id}
                    style={styles.list}
                    contentContainerStyle={styles.listContent}
                    keyboardShouldPersistTaps="handled"
                    showsVerticalScrollIndicator={false}
                    ItemSeparatorComponent={() => <View style={styles.separator} />}
                    ListEmptyComponent={
                      <Text style={styles.empty}>
                        No chats yet. Start one with New, or open a recording and tap Chat.
                      </Text>
                    }
                    renderItem={({ item }) => (
                      <ChatDrawerRow
                        item={item}
                        selected={item.id === active?.id}
                        onOpen={() => void openThread(item)}
                        onDelete={() => confirmDelete(item)}
                      />
                    )}
                  />
                )}
              </View>
            </AppBackground>
          </Animated.View>
        </View>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: "transparent" },
  bar: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: 16,
    paddingBottom: 10,
    zIndex: 2,
  },
  barIcon: {
    width: 40,
    height: 40,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: "#ffffff",
    borderRadius: 999,
  },
  barIconPressed: { opacity: 0.72 },
  chatsIcon: {
    width: 16,
    height: 10,
    justifyContent: "space-between",
  },
  chatsBar: {
    height: 2.5,
    borderRadius: 999,
    backgroundColor: "#243748",
  },
  barTitle: {
    flex: 1,
    textAlign: "center",
    color: "#ffffff",
    fontSize: 17,
    fontWeight: "600",
    marginHorizontal: 12,
  },
  context: {
    marginHorizontal: 16,
    marginBottom: 6,
    color: "#ffffff",
    fontSize: 13,
    fontWeight: "600",
  },
  error: { color: "#fca5a5", marginHorizontal: 16, marginBottom: 6 },
  body: { flex: 1 },
  thread: { flex: 1, backgroundColor: "transparent" },
  overlay: { ...StyleSheet.absoluteFill },
  backdrop: {
    ...StyleSheet.absoluteFill,
    backgroundColor: "rgba(15, 23, 42, 0.45)",
  },
  drawer: {
    position: "absolute",
    top: 0,
    bottom: 0,
    left: 0,
    backgroundColor: "transparent",
  },
  drawerSurface: { flex: 1 },
  drawerContent: {
    flex: 1,
    paddingTop: 16,
  },
  drawerHeading: {
    color: "#ffffff",
    fontSize: 17,
    fontWeight: "600",
    paddingHorizontal: 16,
    paddingBottom: 8,
  },
  drawerSpinner: { marginTop: 28 },
  list: { flex: 1, backgroundColor: "transparent" },
  listContent: {
    paddingBottom: 16,
    flexGrow: 1,
    backgroundColor: "transparent",
  },
  separator: {
    height: StyleSheet.hairlineWidth,
    backgroundColor: "rgba(255, 255, 255, 0.18)",
    marginLeft: 16,
  },
  empty: {
    color: "#cbd5e1",
    textAlign: "center",
    marginTop: 28,
    marginHorizontal: 16,
    lineHeight: 20,
  },
  row: {
    flexDirection: "row",
    alignItems: "center",
    backgroundColor: "transparent",
    paddingLeft: 16,
    paddingRight: 4,
  },
  rowSelected: { backgroundColor: "#243748" },
  rowMain: {
    flex: 1,
    gap: 2,
    paddingVertical: 14,
  },
  rowTitle: { fontSize: 17, fontWeight: "600", color: "#ffffff" },
  rowMeta: { fontSize: 13, color: "#cbd5e1" },
  iconButton: {
    width: 44,
    height: 44,
    alignItems: "center",
    justifyContent: "center",
  },
});
