import "../global.css";
import { DarkTheme, Stack, ThemeProvider } from "expo-router";
import { StatusBar } from "expo-status-bar";
import "react-native-reanimated";
import { GestureHandlerRootView } from "react-native-gesture-handler";
import {
  AssistantRuntimeProvider,
  AuiConfig,
  Suggestions,
  Tools,
} from "@assistant-ui/react-native";
import { AppBackground } from "@/components/app-background";
import toolkit from "@/components/tools";
import { useChatRuntime } from "@/hooks/use-chat-runtime";

const navigationTheme = {
  ...DarkTheme,
  colors: {
    ...DarkTheme.colors,
    background: "transparent",
    card: "rgba(15, 23, 42, 0.38)",
    text: "#f8fafc",
    border: "rgba(255, 255, 255, 0.12)",
    primary: "#ffffff",
  },
};

export default function RootLayout() {
  const runtime = useChatRuntime();
  const config = AuiConfig({
    tools: Tools({ toolkit }),
    suggestions: Suggestions([
      {
        title: "Summarize",
        label: "my recent recordings",
        prompt: "Summarize my most recent recordings.",
      },
      {
        title: "Find",
        label: "mentions of a topic",
        prompt: "Search my transcripts for action items.",
      },
      {
        title: "What did I say",
        label: "in my last recording?",
        prompt: "What did I talk about in my latest recording?",
      },
    ]),
  });

  return (
    <GestureHandlerRootView style={{ flex: 1 }}>
      <AppBackground>
        <AssistantRuntimeProvider runtime={runtime} config={config}>
          <ThemeProvider value={navigationTheme}>
            <Stack
              screenOptions={{
                headerShown: false,
                contentStyle: { backgroundColor: "transparent" },
              }}
            >
              <Stack.Screen name="(tabs)" />
            </Stack>
            <StatusBar style="light" />
          </ThemeProvider>
        </AssistantRuntimeProvider>
      </AppBackground>
    </GestureHandlerRootView>
  );
}
