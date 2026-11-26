import { useEffect, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { testConnection } from "@/lib/api";
import { loadSettings, saveSettings, saveThreadId } from "@/lib/settings";

export default function SettingsScreen() {
  const [baseUrl, setBaseUrl] = useState("");
  const [bearerToken, setBearerToken] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    void (async () => {
      const settings = await loadSettings();
      setBaseUrl(settings.baseUrl);
      setBearerToken(settings.bearerToken);
      setLoading(false);
    })();
  }, []);

  const onTest = async () => {
    setSaving(true);
    setMessage(null);
    try {
      await saveSettings({ baseUrl, bearerToken });
      setMessage(await testConnection(baseUrl, bearerToken));
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Connection failed");
    } finally {
      setSaving(false);
    }
  };

  const onSave = async () => {
    setSaving(true);
    setMessage(null);
    try {
      await saveSettings({ baseUrl, bearerToken });
      setMessage("Saved. Native uploader will use these values.");
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSaving(false);
    }
  };

  const onNewChat = async () => {
    await saveThreadId(null);
    setMessage("Next chat message starts a new thread.");
  };

  if (loading) {
    return (
      <View style={styles.centered}>
        <ActivityIndicator color="#ffffff" />
      </View>
    );
  }

  return (
    <View style={styles.container}>
      <Text style={styles.label}>PC server URL</Text>
      <TextInput
        autoCapitalize="none"
        autoCorrect={false}
        keyboardType="url"
        placeholder="http://192.168.1.20:8000"
        placeholderTextColor="#94a3b8"
        style={styles.input}
        value={baseUrl}
        onChangeText={setBaseUrl}
      />
      <Text style={styles.hint}>
        Simulator: http://127.0.0.1:8000. A real iPhone on the same Wi-Fi:
        http://192.168.1.88:8000.
      </Text>

      <Text style={styles.label}>API bearer token</Text>
      <TextInput
        autoCapitalize="none"
        autoCorrect={false}
        secureTextEntry
        placeholder="Same as API_BEARER_TOKEN in server/.env"
        placeholderTextColor="#94a3b8"
        style={styles.input}
        value={bearerToken}
        onChangeText={setBearerToken}
      />

      <Pressable
        style={[styles.button, saving && styles.disabled]}
        disabled={saving}
        onPress={() => void onTest()}
      >
        <Text style={styles.buttonText}>
          {saving ? "Checking…" : "Test connection"}
        </Text>
      </Pressable>

      <Pressable
        style={styles.secondary}
        disabled={saving}
        onPress={() => void onSave()}
      >
        <Text style={styles.secondaryText}>Save without testing</Text>
      </Pressable>

      <Pressable style={styles.secondary} onPress={() => void onNewChat()}>
        <Text style={styles.secondaryText}>Start a new chat thread</Text>
      </Pressable>

      {message ? <Text style={styles.message}>{message}</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  centered: { flex: 1, alignItems: "center", justifyContent: "center" },
  container: {
    flex: 1,
    backgroundColor: "transparent",
    padding: 20,
    gap: 8,
  },
  label: {
    marginTop: 12,
    fontSize: 13,
    fontWeight: "700",
    color: "#ffffff",
    textTransform: "uppercase",
    letterSpacing: 0.3,
  },
  input: {
    backgroundColor: "rgba(15, 23, 42, 0.55)",
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: "rgba(255, 255, 255, 0.16)",
    borderRadius: 12,
    paddingHorizontal: 14,
    paddingVertical: 12,
    fontSize: 16,
    color: "#f8fafc",
  },
  hint: { color: "#cbd5e1", fontSize: 13, marginBottom: 4 },
  button: {
    marginTop: 20,
    backgroundColor: "#ffffff",
    borderRadius: 12,
    paddingVertical: 14,
    alignItems: "center",
  },
  disabled: { opacity: 0.7 },
  buttonText: { color: "#243748", fontWeight: "700", fontSize: 16 },
  secondary: {
    marginTop: 12,
    backgroundColor: "#ffffff",
    borderRadius: 12,
    paddingVertical: 12,
    alignItems: "center",
  },
  secondaryText: { color: "#243748", fontWeight: "600" },
  message: { marginTop: 12, color: "#e2e8f0" },
});
