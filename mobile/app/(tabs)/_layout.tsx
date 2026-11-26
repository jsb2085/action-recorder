import { Tabs } from "expo-router";
import {
  CalendarDays,
  Library,
  MessageCircle,
  Mic,
  Settings,
} from "lucide-react-native";
import { Icon } from "@/components/ui/icon";

export default function TabsLayout() {
  return (
    <Tabs
      screenOptions={{
        headerShadowVisible: false,
        headerStyle: { backgroundColor: "transparent" },
        headerTintColor: "#f8fafc",
        headerTitleStyle: { color: "#f8fafc" },
        sceneStyle: { backgroundColor: "transparent" },
        tabBarStyle: {
          backgroundColor: "rgba(15, 23, 42, 0.38)",
          borderTopColor: "rgba(255, 255, 255, 0.12)",
        },
        tabBarActiveTintColor: "#ffffff",
        tabBarInactiveTintColor: "#cbd5e1",
      }}
    >
      <Tabs.Screen
        name="index"
        options={{
          title: "Record",
          tabBarIcon: ({ color, size }) => (
            <Icon as={Mic} color={color} size={size} />
          ),
        }}
      />
      <Tabs.Screen
        name="library"
        options={{
          title: "Library",
          tabBarIcon: ({ color, size }) => (
            <Icon as={Library} color={color} size={size} />
          ),
        }}
      />
      <Tabs.Screen
        name="week"
        options={{
          title: "Week",
          tabBarIcon: ({ color, size }) => (
            <Icon as={CalendarDays} color={color} size={size} />
          ),
        }}
      />
      <Tabs.Screen
        name="chat"
        options={{
          title: "Chat",
          headerShown: false,
          tabBarIcon: ({ color, size }) => (
            <Icon as={MessageCircle} color={color} size={size} />
          ),
        }}
      />
      <Tabs.Screen
        name="settings"
        options={{
          title: "Settings",
          tabBarIcon: ({ color, size }) => (
            <Icon as={Settings} color={color} size={size} />
          ),
        }}
      />
      <Tabs.Screen
        name="recording/[id]"
        options={{
          href: null,
          title: "Recording",
        }}
      />
    </Tabs>
  );
}
