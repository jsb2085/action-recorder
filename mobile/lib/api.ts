import { loadSettings } from "./settings";

export type RecordingInsight = {
  id: string;
  text: string;
};

export type Recording = {
  id: string;
  title: string | null;
  status: "processing" | "ready" | "failed";
  created_at: string;
  duration_seconds: number | null;
  transcript: string | null;
  summary: string | null;
  error: string | null;
  takeaways?: RecordingInsight[];
  tasks?: RecordingInsight[];
};

export type DigestInsight = {
  id: string;
  text: string;
  recording_id: string;
  recording_title: string | null;
};

export type InsightDay = {
  date: string;
  takeaways: DigestInsight[];
  tasks: DigestInsight[];
};

export type InsightsDigest = {
  days: number;
  timezone: string;
  entries: InsightDay[];
};

export type Thread = {
  id: string;
  title: string | null;
  created_at: string;
  updated_at: string;
  recording_id: string | null;
};

export type Message = {
  id: string;
  thread_id: string;
  role: string;
  content: string;
  created_at: string;
};

export type ThreadDetail = Thread & { messages: Message[] };

async function authHeaders(
  extra?: Record<string, string>,
): Promise<{ baseUrl: string; headers: Record<string, string> }> {
  const settings = await loadSettings();
  if (!settings.bearerToken) {
    throw new Error("Set your API bearer token in Settings.");
  }
  return {
    baseUrl: settings.baseUrl,
    headers: {
      Authorization: `Bearer ${settings.bearerToken}`,
      ...(extra ?? {}),
    },
  };
}

async function parseJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `Request failed (${res.status})`);
  }
  return res.json() as Promise<T>;
}

export async function testConnection(
  baseUrl: string,
  bearerToken: string,
): Promise<string> {
  const root = baseUrl.trim().replace(/\/$/, "");
  if (!root) throw new Error("Enter the server URL first.");
  let health: Response;
  try {
    health = await fetch(`${root}/health`);
  } catch (err) {
    const detail = err instanceof Error ? err.message : "network error";
    throw new Error(`Cannot reach ${root}. ${detail}`);
  }
  if (!health.ok) {
    throw new Error(`Server answered ${health.status} at ${root}/health`);
  }
  if (!bearerToken.trim()) {
    return "Server is reachable. Paste the API bearer token, then test again.";
  }
  const recordings = await fetch(`${root}/recordings`, {
    headers: { Authorization: `Bearer ${bearerToken.trim()}` },
  });
  if (recordings.status === 401) {
    throw new Error("Server is reachable, but the bearer token was rejected.");
  }
  if (!recordings.ok) {
    throw new Error(`Recordings request failed (${recordings.status}).`);
  }
  const rows = (await recordings.json()) as unknown[];
  return `Connected. ${rows.length} recording${rows.length === 1 ? "" : "s"} on the server.`;
}

export async function listRecordings(query?: string): Promise<Recording[]> {
  const { baseUrl, headers } = await authHeaders();
  const needle = query?.trim();
  const params = needle ? `?q=${encodeURIComponent(needle)}` : "";
  const res = await fetch(`${baseUrl}/recordings${params}`, { headers });
  return parseJson(res);
}

export async function deleteRecording(id: string): Promise<void> {
  const { baseUrl, headers } = await authHeaders();
  const res = await fetch(`${baseUrl}/recordings/${id}`, {
    method: "DELETE",
    headers,
  });
  if (res.status === 204) return;
  const text = await res.text();
  throw new Error(text || `Request failed (${res.status})`);
}

export async function getRecording(id: string): Promise<Recording> {
  const { baseUrl, headers } = await authHeaders();
  const res = await fetch(`${baseUrl}/recordings/${id}`, { headers });
  return parseJson(res);
}

export async function getInsights(days = 7): Promise<InsightsDigest> {
  const { baseUrl, headers } = await authHeaders();
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const params = new URLSearchParams({
    days: String(days),
    timezone,
  });
  const res = await fetch(`${baseUrl}/insights?${params.toString()}`, { headers });
  return parseJson(res);
}

export async function recordingAudioUrl(id: string): Promise<{
  url: string;
  headers: Record<string, string>;
}> {
  const { baseUrl, headers } = await authHeaders();
  return { url: `${baseUrl}/recordings/${id}/audio`, headers };
}

export async function uploadRecordingFile(
  uri: string,
  durationSeconds?: number,
): Promise<Recording> {
  const { baseUrl, headers } = await authHeaders();
  const form = new FormData();
  form.append("file", {
    uri,
    name: "recording.m4a",
    type: "audio/m4a",
  } as unknown as Blob);
  if (typeof durationSeconds === "number") {
    form.append("duration_seconds", String(durationSeconds));
  }
  const res = await fetch(`${baseUrl}/recordings`, {
    method: "POST",
    headers,
    body: form,
  });
  return parseJson(res);
}

export async function listThreads(): Promise<Thread[]> {
  const { baseUrl, headers } = await authHeaders();
  const res = await fetch(`${baseUrl}/threads`, { headers });
  return parseJson(res);
}

export async function getThread(id: string): Promise<ThreadDetail> {
  const { baseUrl, headers } = await authHeaders();
  const res = await fetch(`${baseUrl}/threads/${id}`, { headers });
  return parseJson(res);
}

export async function deleteThread(id: string): Promise<void> {
  const { baseUrl, headers } = await authHeaders();
  const res = await fetch(`${baseUrl}/threads/${id}`, {
    method: "DELETE",
    headers,
  });
  if (res.status === 204) return;
  const text = await res.text();
  throw new Error(text || `Request failed (${res.status})`);
}

export async function createThread(options?: {
  title?: string;
  recordingId?: string;
}): Promise<Thread> {
  const { baseUrl, headers } = await authHeaders();
  const res = await fetch(`${baseUrl}/threads`, {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({
      title: options?.title ?? null,
      recording_id: options?.recordingId ?? null,
    }),
  });
  return parseJson(res);
}

export type ChatEvent =
  | { type: "thread"; thread_id: string }
  | { type: "delta"; text: string }
  | { type: "done"; text: string }
  | { type: "error"; message: string };